"""proto 代理的行为测试：Attach 透传、安全校验、stdio 隔离、参考客户端握手。

Input:  scripts/proto_proxy.py、scripts/proto_client_example.py、scripts/cli.py；临时目录里的
        mock AF_UNIX 服务端和假实例（config.json + 只写标记的 bridge.py）；子进程的 stdin/stdout
Output: unittest 结果
Pos:    tests/ 下按功能放的 proto 测试。不连真 IM、不调真模型、不碰 app/ 和真实实例；
        安全校验只看拦不拦，不读源码文字
"""
import ast
import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "scripts" / "proto_proxy.py"
CLIENT = ROOT / "scripts" / "proto_client_example.py"
CLI = ROOT / "scripts" / "cli.py"
TIMEOUT = 20


def _wait(predicate, timeout=5.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class MockProtoServer:
    """假协议服务端：每个连接一个线程，默认按行回显；handler 可改成回 JSON-RPC 应答。"""

    def __init__(self, path, handler=None, banner=b"", tail=b'{"eof":true}\n', eof_delay=0.0):
        self.path = str(path)
        self.handler = handler
        self.banner = banner
        self.tail = tail
        self.eof_delay = eof_delay
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        os.chmod(self.path, 0o600)   # 和产品一致：只给本人的 0600
        self.sock.listen(16)
        self.sock.settimeout(0.1)
        self.stop = threading.Event()
        self.connections = 0
        self.eofs = 0
        self.threads = []
        self.accept_thread = threading.Thread(target=self._accept, daemon=True)
        self.accept_thread.start()

    def _accept(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.connections += 1
            thread = threading.Thread(target=self._serve, args=(conn,), daemon=True)
            thread.start()
            self.threads.append(thread)

    def _serve(self, conn):
        try:
            if self.banner:
                conn.sendall(self.banner)
            buf = b""
            while not self.stop.is_set():
                data = conn.recv(4096)
                if not data:
                    self.eofs += 1
                    if self.eof_delay:
                        time.sleep(self.eof_delay)
                    if self.tail:
                        conn.sendall(self.tail)
                    return
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if self.handler:
                        self.handler(conn, line)
                    else:
                        conn.sendall(line + b"\n")
        except OSError:
            return
        finally:
            conn.close()

    def close(self):
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self.accept_thread.join(2)
        for thread in self.threads:
            thread.join(2)
        if os.path.exists(self.path):
            os.unlink(self.path)


def _make_instance(root, with_bridge=True):
    """假实例：config.json、state/ 和 bridge.py；bridge 被加载时把标记文件写出来。"""
    instance = Path(root) / "instance"
    (instance / "state").mkdir(parents=True)
    os.chmod(instance, 0o755)
    (instance / "config.json").write_text('{"name":"t"}\n', encoding="utf-8")
    marker = Path(root) / "bridge-loaded"
    if with_bridge:
        (instance / "bridge.py").write_text(
            "import os\n"
            "def run_standalone_proto(in_fd, out_fd):\n"
            f"    open({str(marker)!r}, 'w').write('loaded')\n"
            "    os.write(out_fd, b'{\"standalone\":true}\\n')\n"
            "    return 0\n",
            encoding="utf-8")
    return instance, marker


def _run_proxy(instance, payload, *args, env=None):
    return subprocess.run([sys.executable, str(PROXY), "--instance", str(instance), *args],
                          input=payload, capture_output=True, timeout=TIMEOUT, env=env)


def _run_cli(*args, env=None):
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True,
                          timeout=TIMEOUT, env=env)


class ProtoCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="yb-proto-"))
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_attach_proxy_passthrough_multiclient_and_eof_preserves_server(self):
        """两个客户端同时经代理说话，各自只收到自己的回声；stdout 零噪声；EOF 只断自己。"""
        instance, _marker = _make_instance(self.tmp)
        state = instance / "state"
        os.chmod(state, 0o755)
        server = MockProtoServer(state / "proto.sock", eof_delay=1.0)
        self.addCleanup(server.close)

        payloads = [b'{"id":1,"path":"a"}\n', b'{"id":2,"path":"b"}\n']
        procs = [subprocess.Popen([sys.executable, str(PROXY), "--instance", str(instance)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in payloads]
        results = [proc.communicate(payload, timeout=TIMEOUT) for proc, payload in zip(procs, payloads)]
        for proc, (out, err), payload in zip(procs, results, payloads):
            self.assertEqual(proc.returncode, 0, err)
            lines = out.decode().splitlines()
            self.assertEqual(lines, [payload.decode().strip(), '{"eof":true}'], out)
            for line in lines:   # stdout 只有协议行，没有任何日志
                self.assertIsInstance(json.loads(line), dict)
            self.assertEqual(err, b"", "诊断不能进 stdout，也不该无话找话")

        self.assertTrue(_wait(lambda: server.connections >= 2), "两个客户端都要连上服务端")
        self.assertTrue(_wait(lambda: server.eofs >= 2), "两个客户端都要各自断开")
        # 服务端还活着：再连一条新的，照样能回声
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(5)
        probe.connect(str(state / "proto.sock"))
        probe.sendall(b'{"alive":true}\n')
        self.assertEqual(probe.recv(4096), b'{"alive":true}\n')
        probe.close()

    def test_socket_security_rejects_world_writable_symlink_and_live_ident(self):
        """全局可写父目录、软链套接字拒连且不回退；活着的 ident.sock 拒 --standalone；0775+0600 放行。"""
        instance, marker = _make_instance(self.tmp)
        state = instance / "state"
        os.chmod(state, 0o755)
        server = MockProtoServer(state / "proto.sock")
        self.addCleanup(server.close)

        os.chmod(state, 0o777)
        world = _run_proxy(instance, b'{"id":1}\n', "--standalone")
        self.assertEqual(world.returncode, 1, world.stderr)
        self.assertIn(b"private", world.stderr + b"world-writable")
        self.assertFalse(marker.exists(), "校验不过时不许回退到 Standalone 加载 bridge")
        self.assertEqual(server.connections, 0, "校验不过时根本不该去连")

        os.chmod(state, 0o775)   # Ubuntu 默认 umask 0002 的正常形状：不误拦
        good = _run_proxy(instance, b'{"id":1}\n')
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(good.stdout.splitlines(), [b'{"id":1}', b'{"eof":true}'])

        os.unlink(state / "proto.sock")
        server.close()
        real_dir = self.tmp / "real" / "state"
        real_dir.mkdir(parents=True)
        os.chmod(real_dir.parent, 0o755)
        real = MockProtoServer(real_dir / "proto.sock")
        self.addCleanup(real.close)
        os.symlink(str(real_dir / "proto.sock"), state / "proto.sock")
        linked = _run_proxy(instance, b'{"id":1}\n', "--standalone")
        self.assertEqual(linked.returncode, 1, linked.stderr)
        self.assertIn(b"not a private socket", linked.stderr)
        self.assertEqual(real.connections, 0, "软链不能跟随")
        self.assertFalse(marker.exists(), "软链被拒后不许回退到 Standalone")

        os.unlink(state / "proto.sock")
        ident = MockProtoServer(state / "ident.sock")
        self.addCleanup(ident.close)
        split = _run_proxy(instance, b"", "--standalone")
        self.assertEqual(split.returncode, 1, split.stderr)
        self.assertIn(b"ident.sock", split.stderr)
        self.assertTrue(_wait(lambda: ident.connections >= 1), "要先连一下确认服务活着")
        self.assertFalse(marker.exists(), "已有服务在跑时绝不加载 bridge")

        ident.close()   # 服务停了，--standalone 才能启；正例：bridge 被加载并把协议字节写给 out_fd
        standalone = _run_proxy(instance, b"", "--standalone")
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        self.assertEqual(standalone.stdout, b'{"standalone":true}\n')
        self.assertTrue(marker.exists(), "没有活着的服务时，--standalone 要加载实例的 bridge")

        # 半死套接字（accept 队列塞满）：_is_live 连不上要限时返回 False，不能永久卡住
        stuck_path = str(self.tmp / "stuck.sock")
        stuck = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stuck.bind(stuck_path)
        stuck.listen(0)
        self.addCleanup(stuck.close)
        filler = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        filler.connect(stuck_path)
        self.addCleanup(filler.close)
        probe_code = (
            "import importlib.util\n"
            f"spec = importlib.util.spec_from_file_location('p', {str(PROXY)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            f"print(module._is_live({stuck_path!r}))\n")
        started = time.monotonic()
        probe_live = subprocess.run([sys.executable, "-c", probe_code], capture_output=True,
                                    text=True, timeout=4)
        self.assertEqual(probe_live.returncode, 0, probe_live.stderr)
        self.assertEqual(probe_live.stdout.strip(), "False")
        self.assertLess(time.monotonic() - started, 3.5, "_is_live 要在超时内返回")

    def test_cli_proto_preserves_caller_cwd_for_default_instance(self):
        """不传 --instance 运行 cli.py proto：沿用调用方 cwd 作为实例目录并转发成功。"""
        instance, _marker = _make_instance(self.tmp)
        state = instance / "state"
        os.chmod(state, 0o755)
        server = MockProtoServer(state / "proto.sock")
        self.addCleanup(server.close)
        env = {k: v for k, v in os.environ.items() if k != "YONTY_BOT_INSTANCE"}
        payload = b'{"id":7,"cwd":"caller"}\n'
        result = subprocess.run([sys.executable, str(CLI), "proto"], input=payload,
                                capture_output=True, timeout=TIMEOUT, cwd=str(instance), env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [payload.strip(), b'{"eof":true}'])
        self.assertEqual(result.stderr, b"", "诊断都走 stderr，正常透传不该有噪声")
        self.assertTrue(_wait(lambda: server.connections >= 1), "要连上 <cwd>/state/proto.sock")

    def test_stdio_isolation_non_inheritable_and_doctor_blocked(self):
        """isolate_stdio 复制出来的 fd 不可继承、print() 只进 stderr；doctor 认策略禁用名单。"""
        probe = (
            "import importlib.util, os, sys\n"
            f"spec = importlib.util.spec_from_file_location('p', {str(PROXY)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "in_fd, out_fd = module.isolate_stdio()\n"
            "print('LOG-NOISE')\n"
            "os.write(out_fd, b'{\"protocol\":true}\\n')\n"
            "sys.stderr.write('IN_FD=%d INHERIT=%s\\n' % (in_fd, os.get_inheritable(out_fd)))\n")
        result = subprocess.run([sys.executable, "-c", probe], capture_output=True, timeout=TIMEOUT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b'{"protocol":true}\n', "stdout 只能有协议字节")
        self.assertIn(b"LOG-NOISE", result.stderr, "print() 要进 stderr")
        self.assertIn(b"IN_FD=0", result.stderr)
        self.assertIn(b"INHERIT=False", result.stderr, "复制出来的 fd 不许被子进程继承")

        env = dict(os.environ, YCP_BLOCKED_HARNESSES="claude, devin")
        for lang, blocked in (("en", "blocked (policy)"), ("zh", "已禁用（策略）")):
            doctor = _run_cli("doctor", "--lang", lang, env=env)
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            for name in ("claude", "devin"):
                self.assertIn(f"{name}: {blocked}" if lang == "en" else f"{name}：{blocked}",
                              doctor.stdout)
                self.assertNotIn(f"{name}: installed", doctor.stdout)
                self.assertNotIn(f"{name}: missing", doctor.stdout)
            self.assertIn("pi", doctor.stdout)

        for args in (("proto", "--help"), ("help", "proto"), ("help", "proto", "--lang", "en")):
            helped = _run_cli(*args)
            self.assertEqual(helped.returncode, 0, helped.stderr)
            self.assertIn("--standalone", helped.stdout)
            self.assertIn("Usage" if "en" in args else "用法", helped.stdout)

    def test_reference_client_under_80_lines_and_runs_handshake(self):
        """参考客户端 <=80 行、纯标准库，能跑通 ready→初始化→订阅→快照→状态→心跳→关闭。"""
        source = CLIENT.read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 80, "参考客户端要严格 <= 80 行")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        stdlib = set(getattr(sys, "stdlib_module_names", ()))
        if stdlib:
            self.assertEqual(imported - stdlib, set(), f"不许用标准库以外的依赖：{imported - stdlib}")

        instance, _marker = _make_instance(self.tmp)
        state = instance / "state"
        os.chmod(state, 0o755)
        received = []

        home = os.path.expanduser("~")

        def handler(conn, line):
            request = json.loads(line)
            received.append(request)
            result = {"status": "ok", "token": "super-secret-token",
                      "path": "/home/private/place", "narration": "hello",
                      "note": f"at {home}/secret and /Users/bob/private"}
            conn.sendall((json.dumps({"jsonrpc": "2.0", "id": request.get("id"), "result": result})
                          + "\n").encode())

        banner = b"yonty-bot proto service ready\n{\"jsonrpc\":\"2.0\",\"method\":\"ycp/ready\",\"params\":{}}\n"
        server = MockProtoServer(state / "proto.sock", handler=handler, banner=banner)
        self.addCleanup(server.close)
        methods = ["initialize", "ycp/subscribe", "bot.snapshot", "bot.status", "ycp/ping", "ycp/shutdown"]

        client = subprocess.run([sys.executable, str(CLIENT), "--socket", str(state / "proto.sock")],
                                capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(client.returncode, 0, client.stderr + client.stdout)
        self.assertNotIn("AttributeError", client.stderr)
        summary = json.loads(client.stdout.strip())
        self.assertTrue(summary["ok"])
        self.assertTrue(summary["summary"]["ycp/ready"], "要认出服务端的 ycp/ready")
        for method in methods:
            self.assertIn(method, summary["summary"])
        self.assertEqual([r.get("method") for r in received], methods)
        self.assertNotIn("super-secret-token", client.stdout)
        self.assertNotIn("/home/private", client.stdout)
        self.assertNotIn("/Users/bob", client.stdout)
        self.assertNotIn(f"{home}/secret", client.stdout)
        status = summary["summary"]["bot.status"]
        self.assertEqual(status["token"], "<redacted>")
        self.assertEqual(status["path"], "<redacted>")
        self.assertEqual(status["narration"], "hello")
        self.assertIn("<redacted>", status["note"])

        cmd_log = self.tmp / "cmd-requests.jsonl"
        cmd_server = self.tmp / "cmd_server.py"
        cmd_server.write_text(
            "import json, sys\n"
            f"log = open({str(cmd_log)!r}, 'a', encoding='utf-8')\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    log.write(line); log.flush()\n"
            "    out = {'jsonrpc': '2.0', 'id': req.get('id'), 'result': {'status': 'ok'}}\n"
            "    sys.stdout.write(json.dumps(out) + '\\n'); sys.stdout.flush()\n",
            encoding="utf-8")
        cmd_line = f"{shlex.quote(sys.executable)} {shlex.quote(str(cmd_server))}"
        cmd_client = subprocess.run([sys.executable, str(CLIENT), "--cmd", cmd_line],
                                    capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(cmd_client.returncode, 0, cmd_client.stderr + cmd_client.stdout)
        self.assertNotIn("AttributeError", cmd_client.stderr)
        self.assertTrue(json.loads(cmd_client.stdout.strip())["ok"])
        cmd_received = [json.loads(line) for line in
                        cmd_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r.get("method") for r in cmd_received], methods)

        for requests in (received, cmd_received):
            init = requests[0]["params"]
            self.assertEqual(init["protocolVersion"], "1.0")
            self.assertEqual(init["clientInfo"], {"name": "proto-client-example", "version": "1.0"})
            self.assertNotIn("protocol", init)
            self.assertEqual(requests[1]["params"], {"types": ["bot.*"]})


if __name__ == "__main__":
    unittest.main()
