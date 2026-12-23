#!/usr/bin/env python3
"""yonty-bot proto：智能双模代理。有活着的 proto.sock 就只做字节透传，没有才按需起独立服务。

Input:  参数 --instance <dir> / --standalone / -h、环境变量 YONTY_BOT_INSTANCE、实例的
        state/proto.sock（Attach）、config.json、bridge.py、state/ident.sock（Standalone）、fd 0
Output: 复制下来的原始 stdout 只写协议字节，诊断一律走 stderr；退出码 0 正常，1 安全拒绝/连不上/
        实例已在跑/实例太旧，2 参数错或实例文件缺失
Pos:    scripts/ 下的 proto 入口，由 scripts/cli.py 的 `proto` 子命令转发。纯标准库，不导入 app/、
        不写实例状态；Attach 只双向透传，绝不给守护进程发停止信号；Standalone 的实现是实例
        bridge.run_standalone_proto（本文件只校验和挂载）
"""
import argparse, errno, importlib.util, os, selectors, socket, stat, struct, sys

SOCK_NAME, READ_SIZE, LONG_PATH = "proto.sock", 65536, 96
_M = {
    "refused": "refusing {path}: {reason} / 拒绝使用 {path}：{reason}",
    "connect": "cannot attach to {path}: {reason} / 连不上 {path}：{reason}",
    "no_service": "no live {path}; start it or pass --standalone / {path} 没有在跑的服务；先起服务，或加 --standalone",
    "not_instance": "{path} is not an instance file / {path} 不是实例文件（需要 config.json 和 bridge.py）",
    "already_running": "a service is already running ({path} is live), not starting a second one / "
                       "这个实例的服务已经在跑（{path} 连得上），拒绝再起一份（防双开脑裂）",
    "needs_upgrade": "{path} has no run_standalone_proto; upgrade the instance / {path} 没有 run_standalone_proto，请升级实例",
    "bridge_failed": "could not load {path}: {reason} / 加载 {path} 失败：{reason}",
    "bad_arg": "--instance needs a directory / --instance 需要一个目录",
    "attached": "attached to running service: {path} / 已连上正在运行的服务：{path}",
}
_HELP = """yonty-bot proto - stdio <-> instance protocol service / 把终端接到实例的协议服务
用法：yonty-bot proto [--instance <目录>] [--standalone] [-h|--help]
--instance <dir>  实例目录（缺省取 YONTY_BOT_INSTANCE，再缺省取当前目录）
--standalone      没有活着的 proto.sock 时，在当前进程加载实例 bridge.py 起服务
stdout 只走协议字节（stdout carries protocol bytes only），诊断都在 stderr。已有服务时只做双向透传：
本地 EOF 只断这一条连接，不会停掉服务；state/ident.sock 还活着时拒绝 --standalone（防双开）。
"""


def _fail(text, code=1):
    print(f"yonty-bot proto: {text}", file=sys.stderr, flush=True)
    return code


def isolate_stdio():
    """复制原 stdout（留给协议），再把 fd 1 指到 stderr；print() 从此只进 stderr。"""
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    out_fd = os.dup(1)
    try:
        os.set_inheritable(out_fd, False)
    except (AttributeError, OSError):
        pass
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return 0, out_fd


def validate_socket_path(sock_path):
    """逐级核对实例目录和 state/（软链、非目录、别人属主、全局可写），再看 proto.sock。返回 (ok, reason)。"""
    path = os.path.abspath(sock_path)
    dirs = (("instance directory", os.path.dirname(os.path.dirname(path))),
            ("state directory", os.path.dirname(path)))
    for label, directory in dirs:
        try:
            st = os.lstat(directory)
        except OSError as exc:
            return False, f"{label} {directory}: {exc.strerror}"
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return False, f"{label} {directory} is not a directory"
        if st.st_uid != os.getuid() or st.st_mode & 0o002:
            return False, f"{label} {directory} is not private to this user"
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True, ""
    except OSError as exc:
        return False, f"cannot lstat {path}: {exc.strerror}"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISSOCK(st.st_mode):
        return False, f"{path} is not a private socket"
    if st.st_uid != os.getuid():
        return False, f"{path} is owned by another user"
    if st.st_mode & 0o077:
        return False, f"{path} is accessible by group/others (mode {oct(st.st_mode & 0o777)})"
    return True, ""


class _Refused(Exception):
    """安全校验不放行：调用方报错退出，绝不回退到 Standalone。"""


def _verify_peer_uid(sock):
    """Linux 用 SO_PEERCRED 核 uid；macOS/BSD 试 LOCAL_PEERCRED；都拿不到时靠 0600 属主校验。"""
    if hasattr(socket, "SO_PEERCRED"):
        try:
            cred = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        except OSError:
            return
        uid = struct.unpack("3i", cred)[1]
        if uid != os.getuid():
            raise _Refused(f"peer uid {uid} is not {os.getuid()}")
        return
    local = getattr(socket, "LOCAL_PEERCRED", None)   # 别引用不存在的 socket.getpeereid
    if local is None or sys.platform != "darwin":
        return
    try:
        cred = sock.getsockopt(0, local, 12)
    except OSError:
        return
    if len(cred) >= 8 and struct.unpack("=I", cred[4:8])[0] != os.getuid():
        raise _Refused("peer uid does not match")


def _raw_connect(sock_path, verify=False, timeout=None):
    """连套接字；Linux 上长路径走 /proc/self/fd/<dir_fd>/<名字> 绕开 108 字节上限。"""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        if len(os.fsencode(sock_path)) >= LONG_PATH and sys.platform.startswith("linux"):
            dir_fd = os.open(os.path.dirname(sock_path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                sock.connect(f"/proc/self/fd/{dir_fd}/{os.path.basename(sock_path)}")
            finally:
                os.close(dir_fd)
        else:
            sock.connect(sock_path)
        if verify:
            _verify_peer_uid(sock)
        return sock
    except BaseException:
        sock.close()
        raise


def _connect_unix(sock_path):
    ok, reason = validate_socket_path(sock_path)
    if not ok:
        raise _Refused(reason)
    return _raw_connect(os.path.abspath(sock_path), verify=True)


def _is_live(sock_path):
    """另一个套接字在不在听：存在、是 socket（不是软链）、连得上。"""
    try:
        if stat.S_ISSOCK(os.lstat(sock_path).st_mode):
            _raw_connect(os.path.abspath(sock_path), timeout=1.0).close()
            return True
    except OSError:
        pass
    return False


def _drain(write, data):
    """反复调 write 把 data 尽量发完；返回剩下没发的，None 表示连接断了。"""
    while data:
        try:
            data = data[write(data):]
        except (BlockingIOError, InterruptedError):
            return data
        except OSError:
            return None
    return b""


def _read(source):
    """读一次：socket 走 recv，其它按 fd 读。None 是这次没读到，b"" 是另一端关了。"""
    try:
        return source.recv(READ_SIZE) if hasattr(source, "recv") else os.read(source, READ_SIZE)
    except (BlockingIOError, InterruptedError):
        return None
    except OSError:
        return b""


def _send(sock, data):
    return _drain(sock.send, data)


def _read_plain_file(fd):
    """逐块读完一个普通文件（不能进 epoll 的输入）；读不了当 EOF，不甩 Traceback。"""
    chunks = []
    try:
        while True:
            chunk = os.read(fd, READ_SIZE)
            if not chunk: break
            chunks.append(chunk)
    except OSError:
        pass
    return b"".join(chunks)


def proxy_stdio_to_socket(sock, in_fd, out_fd):
    """双向非阻塞透传。stdin EOF 只关写半边，等发完所有回包、服务端断开再冲刷返回 0；服务端断开就冲刷完返回 0。
    stdin 是普通文件（`< req.jsonl`）或别的进不了 epoll 的 fd 时（register 抛 PermissionError），改为把文件逐块读净、
    发完再关写半边，后面只等回包，不把 PermissionError 甩成 Traceback。"""
    sock.setblocking(False)
    sel = selectors.DefaultSelector()
    pending, in_open = b"", True
    try:
        sel.register(sock, selectors.EVENT_READ, "sock")
        try:
            sel.register(in_fd, selectors.EVENT_READ, "in")
        except (PermissionError, OSError):
            in_open, pending = False, _read_plain_file(in_fd)
        pending = _send(sock, pending)
        if pending is None: return 0
        if not in_open and not pending:
            try:
                sock.shutdown(socket.SHUT_WR)   # 请求已全部发出：只关本连接的写半边
            except OSError:
                return 0
        while True:
            events = sel.select(None)   # stdin 关掉后等所有回帧与服务端关闭，不按空闲超时提前退出
            for key, _mask in events:
                if key.data == "sock":
                    data = _read(sock)
                    if data == b"" or (data and _drain(lambda chunk: os.write(out_fd, chunk), data) != b""):
                        return 0
                    continue
                chunk = _read(in_fd)
                if chunk:
                    pending += chunk
                elif chunk == b"":
                    in_open = False
                    sel.unregister(in_fd)
                    try:
                        sock.shutdown(socket.SHUT_WR)   # 只关本连接的写半边，不碰服务
                    except OSError:
                        return 0
            pending = _send(sock, pending)
            if pending is None or (not in_open and not pending and not events):
                return 0
    finally:
        sel.close()


def run_standalone(instance_dir, in_fd, out_fd):
    """在当前进程里加载实例 bridge.py 起服务并挂上 stdio；已有活着的服务就拒绝。"""
    bridge = os.path.join(instance_dir, "bridge.py")
    for path in (os.path.join(instance_dir, "config.json"), bridge):
        if not os.path.isfile(path):
            return _fail(_M["not_instance"].format(path=path), 2)
    ident = os.path.join(instance_dir, "state", "ident.sock")
    if _is_live(ident):
        return _fail(_M["already_running"].format(path=ident))
    spec = importlib.util.spec_from_file_location("yonty_bot_instance_bridge", bridge)
    if spec is None or spec.loader is None:
        return _fail(_M["bridge_failed"].format(path=bridge, reason="not importable"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["yonty_bot_instance_bridge"] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:   # 实例自己的代码坏了：说清原因，别起半份服务
        return _fail(_M["bridge_failed"].format(path=bridge, reason=f"{type(exc).__name__}: {exc}"))
    entry = getattr(module, "run_standalone_proto", None)   # Wave 2 的入口，旧实例没有
    if entry is None:
        return _fail(_M["needs_upgrade"].format(path=bridge))
    return int(entry(in_fd, out_fd))

def _parse(argv):
    parser = argparse.ArgumentParser(prog="yonty-bot proto", add_help=False, exit_on_error=False)
    parser.add_argument("--instance", default=os.environ.get("YONTY_BOT_INSTANCE") or os.getcwd())
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("-h", "--help", action="store_true")
    try:
        ns, rest = parser.parse_known_args(argv)
    except argparse.ArgumentError:
        return "", False, False, _M["bad_arg"]
    if rest or not ns.instance:
        return ns.instance, ns.standalone, False, _M["bad_arg"] if not rest else f"unknown argument: {rest[0]}"
    return ns.instance, ns.standalone, ns.help, ""


def run_cli(argv):
    instance, standalone, want_help, err = _parse(argv)
    if err:
        return _fail(err, 2)
    if want_help:
        sys.stdout.write(_HELP)
        return 0
    in_fd, out_fd = isolate_stdio()
    sock_path = os.path.join(os.path.abspath(instance), "state", SOCK_NAME)
    ok, reason = validate_socket_path(sock_path)
    if not ok:   # 校验不过就报错退出，绝不回退 Standalone
        return _fail(_M["refused"].format(path=sock_path, reason=reason))
    if not os.path.lexists(sock_path):
        if standalone:
            return run_standalone(instance, in_fd, out_fd)
        return _fail(_M["no_service"].format(path=sock_path))
    try:
        sock = _connect_unix(sock_path)
    except _Refused as exc:
        return _fail(_M["refused"].format(path=sock_path, reason=str(exc)))
    except OSError as exc:
        if standalone and exc.errno in (errno.ENOENT, errno.ECONNREFUSED):
            return run_standalone(instance, in_fd, out_fd)
        return _fail(_M["connect"].format(path=sock_path, reason=exc.strerror or str(exc)))
    if standalone:
        sys.stderr.write(_M["attached"].format(path=sock_path) + "\n")
        sys.stderr.flush()
    try:
        return proxy_stdio_to_socket(sock, in_fd, out_fd)
    finally:
        sock.close()


if __name__ == "__main__":
    try:
        sys.exit(run_cli(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
