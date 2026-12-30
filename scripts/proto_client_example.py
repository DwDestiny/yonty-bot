#!/usr/bin/env python3
"""最小参考客户端：纯标准库走完 ycp/ready → 初始化 → 订阅 → 快照 → 状态 → 心跳 → 关闭。

Input:  --socket <path> 或 --cmd "<命令>"（连 stdio）；缺省 <YONTY_BOT_INSTANCE>/state/proto.sock
Output: 一行脱敏 JSON 摘要（去掉凭据和家目录/绝对路径片段，带 ycp/ready 是否收到）；握手失败打印错误并退 1
Pos:    scripts/ 下的文档用示例，不连真 IM、不调真模型；服务端见实例 bridge.run_standalone_proto
"""
import argparse, json, os, re, shlex, socket, subprocess, sys

STEPS = (("initialize", {"protocolVersion": "1.0",
                         "clientInfo": {"name": "proto-client-example", "version": "1.0"}}),
         ("ycp/subscribe", {"types": ["bot.*"]}),
         ("bot.snapshot", {}), ("bot.status", {}), ("ycp/ping", {}), ("ycp/shutdown", {}))
_SECRET = ("token", "secret", "key", "password", "credential", "path", "home")
_READY = []
_PATH_RE = re.compile(re.escape(os.path.expanduser("~")) + r"""[^\s"']*|/(?:home|Users)/[^\s"']*""")

def _redact(value, key=""):
    if key and any(word in key.lower() for word in _SECRET): return "<redacted>"
    if isinstance(value, dict): return {k: _redact(v, k) for k, v in value.items()}
    if isinstance(value, list): return [_redact(v) for v in value]
    return _PATH_RE.sub("<redacted>", value)[:120] if isinstance(value, str) else value

def _connect(args):
    if args.cmd:
        proc = subprocess.Popen(shlex.split(args.cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return proc.stdout, proc.stdin, proc
    path = args.socket or os.path.join(os.environ.get("YONTY_BOT_INSTANCE", "."), "state", "proto.sock")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); sock.settimeout(args.timeout)
    try: sock.connect(path)
    except OSError as e: sock.close(); raise SystemExit(f"proto: cannot connect to {path}: {e}")
    stream = sock.makefile("rwb")
    return stream, stream, sock

def _call(reader, writer, rid, method, params):
    writer.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n").encode())
    writer.flush()
    while True:
        raw = reader.readline()
        if not raw: raise SystemExit(f"proto: connection closed before {method}")
        try: msg = json.loads(raw.decode("utf-8", "replace").strip())
        except ValueError: continue   # 前导非 JSON 行（欢迎语、日志）直接跳过
        if msg.get("method") == "ycp/ready":
            _READY.append(True); continue
        if msg.get("id") == rid: return msg

def _close(closer):
    if not isinstance(closer, subprocess.Popen): return closer.close()
    for pipe in (closer.stdin, closer.stdout):
        if pipe: pipe.close()
    try: closer.wait(timeout=5)
    except subprocess.TimeoutExpired:
        closer.terminate()
        try: closer.wait(timeout=5)
        except subprocess.TimeoutExpired: closer.kill()

def main(argv=None):
    parser = argparse.ArgumentParser(description="minimal stdlib client for yonty-bot proto")
    parser.add_argument("--socket", default="")
    parser.add_argument("--cmd", default="")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    reader, writer, closer = _connect(args)
    summary = {}
    try:
        for rid, (method, params) in enumerate(STEPS, 1):
            msg = _call(reader, writer, rid, method, params)
            if "error" in msg:
                print(json.dumps({"step": method, "error": _redact(msg["error"])}, ensure_ascii=False))
                return 1
            summary[method] = _redact(msg.get("result"))
    finally:
        _close(closer)
    summary["ycp/ready"] = bool(_READY)
    print(json.dumps({"ok": True, "steps": len(summary), "summary": summary}, ensure_ascii=False, sort_keys=True))
    return 0

if __name__ == "__main__":
    sys.exit(main())
