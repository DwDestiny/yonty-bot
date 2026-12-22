#!/usr/bin/env python3
"""yonty-bot 统一命令行入口：分发 version、demo、setup、doctor、proto、help。

Input:  命令行参数、仓库 VERSION 文件、本机 PATH 里的 python3/git/node、编程智能体 CLI 与
        环境变量 YCP_BLOCKED_HARNESSES（策略禁用的 CLI 名单，逗号分隔）
Output: 版本号、帮助、中英体检结论；demo/setup/proto 转发 scripts/ 下脚本的输出和退出码
Pos:    pyproject.toml 的 console script `yonty-bot = scripts.cli:main`；scripts/ 下的统一入口，
        只做分发和只读体检，不导入实例运行态、不写配置、不打印路径或凭据
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_PYTHON = (3, 9)
MIN_NODE_MAJOR = 18
AGENT_CLIS = ("claude", "agy", "devin", "pi", "zcode")


def _read_version():
    version_file = ROOT / "VERSION"
    if version_file.is_file():
        return version_file.read_text(encoding="utf-8").strip()
    try:
        from importlib.metadata import version
        return version("yonty-bot")
    except Exception:
        return "unknown"


def _script(name):
    """优先仓库脚本目录；把包装成可安装包时也认包内同目录脚本。"""
    candidate = ROOT / "scripts" / name
    if candidate.is_file():
        return candidate
    beside = Path(__file__).resolve().with_name(name)
    return beside if beside.is_file() else candidate


def _help(lang="zh"):
    version = _read_version()
    if lang == "en":
        return f"""yonty-bot {version} - unified command line entry

Usage: yonty-bot <command> [options]

Commands:
  version              Print "yonty-bot <VERSION>"
  demo [args...]       Run the 30-second interactive demo (scripts/demo.py)
  setup [args...]      Run the interactive setup wizard (scripts/setup.py)
  doctor [--lang en|zh] Check Python, git, Node.js and coding-agent CLIs
  proto [options]      Attach stdio to an instance protocol socket (scripts/proto_proxy.py)
  help [command]       Show this help

Quickest start:
  git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
  ./install.sh --demo          # clone/update, then try the demo
  ./install.sh                 # clone/update, then run the setup wizard
  python3 scripts/setup.py     # or run the wizard directly in a checkout
  python3 -m pip install -e .  # optional: install the yonty-bot command
"""
    return f"""yonty-bot {version} - 统一命令行入口

用法：yonty-bot <子命令> [参数]

子命令：
  version              打印 "yonty-bot <VERSION>"
  demo [参数...]       运行 30 秒交互演示（scripts/demo.py）
  setup [参数...]      运行交互上手向导（scripts/setup.py）
  doctor [--lang en|zh] 检查本机 Python、git、Node.js 和编程智能体 CLI
  proto [参数...]      把 stdio 接到实例的协议服务（scripts/proto_proxy.py）
  help [子命令]        显示本帮助

最快上手：
  git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
  ./install.sh --demo          # 克隆/更新后直接跑演示
  ./install.sh                 # 克隆/更新后进入上手向导
  python3 scripts/setup.py     # 也可以直接在检出目录里跑向导
  python3 -m pip install -e .  # 可选：安装 yonty-bot 命令
"""


def _sub_help(command, lang="zh"):
    """子命令的帮助文本：doctor 和 version 各自打印用法，不真的体检或报未知参数。"""
    version = _read_version()
    if command == "version":
        if lang == "en":
            return f"""yonty-bot {version} - version

Usage: yonty-bot version [-h|--help]

Print "yonty-bot <VERSION>".
"""
        return f"""yonty-bot {version} - 版本号

用法：yonty-bot version [-h|--help]

打印 "yonty-bot <VERSION>"。
"""
    if command == "doctor":
        if lang == "en":
            return """yonty-bot doctor - check the local environment

Usage: yonty-bot doctor [--lang en|zh] [-h|--help]

Checks Python, git, Node.js and the coding-agent CLIs (claude, agy, devin, pi, zcode).
CLIs listed in YCP_BLOCKED_HARNESSES show as blocked (policy) and are not probed.
It only reads the environment; it does not change configuration or print credentials.
"""
        return """yonty-bot doctor - 检查本机环境

用法：yonty-bot doctor [--lang en|zh] [-h|--help]

检查本机 Python、git、Node.js 和编程智能体 CLI（claude、agy、devin、pi、zcode）。
YCP_BLOCKED_HARNESSES 里列出的 CLI 显示为已禁用（策略），不去探测。
只读体检，不改配置，不打印凭据。
"""
    if command == "proto":
        if lang == "en":
            return """yonty-bot proto - attach this terminal to an instance's protocol service

Usage: yonty-bot proto [--instance <dir>] [--standalone] [-h|--help]

  --instance <dir>  instance directory (default: YONTY_BOT_INSTANCE, then the cwd)
  --standalone      with no live proto.sock, load the instance bridge.py and serve here

stdout carries protocol bytes only; diagnostics go to stderr. A local EOF closes only
this connection, never the service; a live state/ident.sock refuses --standalone.
"""
        return """yonty-bot proto - 把当前终端接到实例的协议服务

用法：yonty-bot proto [--instance <目录>] [--standalone] [-h|--help]

  --instance <目录>  实例目录（缺省取 YONTY_BOT_INSTANCE，再缺省取当前目录）
  --standalone       没有活着的 proto.sock 时，在当前进程加载实例 bridge.py 起服务

stdout 只走协议字节，诊断都在 stderr。本地 EOF 只断这一条连接，不会停掉服务；
state/ident.sock 还活着时拒绝 --standalone（防双开）。
"""
    return _help(lang)


def _lang_arg(args, default="zh"):
    """从参数里取 --lang en|zh，其余参数原样返回；语言非法时返回错误信息。"""
    lang = default
    rest = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--lang":
            if i + 1 >= len(args):
                return None, None, "--lang needs en or zh"
            lang = args[i + 1]
            i += 2
            continue
        if arg.startswith("--lang="):
            lang = arg.split("=", 1)[1]
            i += 1
            continue
        rest.append(arg)
        i += 1
    if lang not in ("zh", "en"):
        return None, None, f"unsupported language: {lang} (use en or zh)"
    return lang, rest, None


def _which(name):
    """只在 PATH 的绝对路径项里查找可执行文件，返回 realpath 解析后的绝对真实路径；否则算未安装。"""
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        candidate = os.path.join(entry, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return os.path.realpath(candidate)
    return ""


def _safe_version(argv):
    """只留下版本号形状的抬头，避免把本机路径或配置内容带进体检输出。"""
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = (result.stdout or result.stderr or "").strip().splitlines()
    if not lines:
        return ""
    match = re.search(r"\bv?\d+(?:\.\d+){1,3}(?:[-+][0-9A-Za-z._-]+)?\b", lines[0])
    return match.group(0) if match else ""


def _doctor(lang):
    zh = lang == "zh"
    out = []
    warnings = 0
    out.append("yonty-bot doctor")
    out.append("")

    py_have = ".".join(str(x) for x in sys.version_info[:3])
    if sys.version_info >= MIN_PYTHON:
        out.append(("Python: OK {have} (>= {need})" if not zh else "Python：正常 {have}（要求 >= {need}）").format(
            have=py_have, need=".".join(str(x) for x in MIN_PYTHON)))
    else:
        warnings += 1
        out.append(("Python: {have} is older than {need} (install Python {need}+)" if not zh
                    else "Python：{have} 低于 {need}（请安装 Python {need} 或更新）").format(
            have=py_have, need=".".join(str(x) for x in MIN_PYTHON)))
        if zh:
            out.append("  macOS: brew install python；Ubuntu/Debian: sudo apt update && sudo apt install python3 python3-venv")
        else:
            out.append("  macOS: brew install python; Ubuntu/Debian: sudo apt update && sudo apt install python3 python3-venv")

    git_bin = _which("git")
    if git_bin:
        git_ver = _safe_version([git_bin, "--version"])
        out.append((f"git: OK {git_ver}".rstrip() if not zh else f"git：正常 {git_ver}".rstrip()))
    else:
        warnings += 1
        out.append("git: missing" if not zh else "git：未安装")
        if zh:
            out.append("  macOS: brew install git；Ubuntu/Debian: sudo apt update && sudo apt install git")
        else:
            out.append("  macOS: brew install git; Ubuntu/Debian: sudo apt update && sudo apt install git")

    node_bin = _which("node")
    node_ver = ""
    node_major = 0
    if node_bin:
        raw = _safe_version([node_bin, "--version"])
        node_ver = raw
        digits = re.match(r"v?(\d+)", raw)
        node_major = int(digits.group(1)) if digits else 0
    if not node_bin:
        out.append(("Node.js: missing (optional; needed for the Feishu/WeCom shared gateway)" if not zh
                    else "Node.js：未安装（可选；飞书/企微共享网关需要）"))
    elif node_major and node_major < MIN_NODE_MAJOR:
        warnings += 1
        out.append((f"Node.js: {node_ver} is older than {MIN_NODE_MAJOR} (optional)" if not zh
                    else f"Node.js：{node_ver} 低于 {MIN_NODE_MAJOR}（可选）"))
    else:
        out.append((f"Node.js: OK {node_ver} (optional)" if not zh
                    else f"Node.js：正常 {node_ver}（可选）").rstrip())

    out.append("")
    out.append("Coding-agent CLIs:" if not zh else "编程智能体 CLI：")
    blocked = {x.strip().lower() for x in os.environ.get("YCP_BLOCKED_HARNESSES", "").split(",") if x.strip()}
    for name in AGENT_CLIS:
        # 策略禁用的不探测（连 PATH 都不看）；其余只查 PATH 里有没有，不替主人启动。
        if name in blocked:
            out.append(f"  {name}: blocked (policy)" if not zh else f"  {name}：已禁用（策略）")
            continue
        if not _which(name):
            out.append(f"  {name}: missing" if not zh else f"  {name}：未安装")
            continue
        out.append(f"  {name}: installed" if not zh else f"  {name}：已安装")

    out.append("")
    if warnings:
        out.append((f"Summary: {warnings} item(s) need attention." if not zh
                    else f"结论：有 {warnings} 项需要注意。"))
    elif zh:
        out.append("结论：基础环境可用。")
    else:
        out.append("Summary: the basic environment is ready.")
    return "\n".join(out)


def _forward(script_name, args, label, keep_cwd=False):
    script = _script(script_name)
    if not script.is_file():
        print(f"{label}: scripts/{script_name} not found / 找不到 scripts/{script_name}", file=sys.stderr)
        print("Run `yonty-bot setup` for the setup wizard, or clone the full repository first.", file=sys.stderr)
        print("先运行 `yonty-bot setup` 进入上手向导，或确认仓库是完整检出。", file=sys.stderr)
        return 1
    try:
        cwd = {} if keep_cwd else {"cwd": str(ROOT)}
        result = subprocess.run([sys.executable, str(script), *args], **cwd)
    except OSError as exc:
        print(f"{label}: could not start {script.name}: {exc}", file=sys.stderr)
        return 1
    return result.returncode


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "help" and len(args) > 1 and args[1] in ("version", "doctor", "proto"):
        lang, help_rest, err = _lang_arg(args[2:])
        if err:
            print(f"yonty-bot help: {err}", file=sys.stderr)
            return 2
        if help_rest:
            print(f"yonty-bot help: unexpected argument: {help_rest[0]}", file=sys.stderr)
            return 2
        print(_sub_help(args[1], lang), end="")
        return 0
    if not args or args[0] in ("-h", "--help", "help"):
        lang, _rest, err = _lang_arg(args[1:] if args and args[0] not in ("-h", "--help") else args)
        if err:
            print(f"yonty-bot: {err}", file=sys.stderr)
            return 2
        print(_help(lang or "zh"), end="")
        return 0

    command, rest = args[0], args[1:]
    if command == "version":
        if any(x in ("-h", "--help") for x in rest):
            lang, _rest, err = _lang_arg(rest)
            if err:
                print(f"yonty-bot version: {err}", file=sys.stderr)
                return 2
            print(_sub_help("version", lang), end="")
            return 0
        print(f"yonty-bot {_read_version()}")
        return 0
    if command == "demo":
        return _forward("demo.py", rest, "demo")
    if command == "setup":
        return _forward("setup.py", rest, "setup")
    if command == "doctor":
        lang, doctor_rest, err = _lang_arg(rest)
        if err:
            print(f"yonty-bot doctor: {err}", file=sys.stderr)
            return 2
        if any(x in ("-h", "--help") for x in doctor_rest):
            print(_sub_help("doctor", lang), end="")
            return 0
        if doctor_rest:
            print(f"yonty-bot doctor: unexpected argument: {doctor_rest[0]}", file=sys.stderr)
            return 2
        print(_doctor(lang))
        return 0
    if command == "proto":
        lang, proto_rest, err = _lang_arg(rest)
        if err:
            print(f"yonty-bot proto: {err}", file=sys.stderr)
            return 2
        if any(x in ("-h", "--help") for x in proto_rest):
            print(_sub_help("proto", lang), end="")
            return 0
        return _forward("proto_proxy.py", proto_rest, "proto", keep_cwd=True)

    print(f"yonty-bot: unknown command: {command}", file=sys.stderr)
    print("Run `yonty-bot --help` for available commands.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
