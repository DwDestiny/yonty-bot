"""Linux/macOS 安装和升级前的系统前提检查。

Input:  PATH 查程序、python/node 版本、系统 tzdata；测试可注入 which/run/version/platform
Output: 机器可判的问题列表和一句给人看的本地化说明
Pos:    scripts/setup.py、scripts/scaffold.py 和 app/upgrade.py 共用的开工前护栏：能一开始就拒的，不做到一半才坏
"""

import importlib.util
import os
import platform as _platform
import re
import subprocess
import sys

MIN_PYTHON = (3, 9)
MIN_NODE_MAJOR = 18


_APP_MODS = {}

def _load_app(name):
    """同目录模块按名字缓存：一次检查里 agents、i18n 会被反复取，不重复执行。"""
    if name not in _APP_MODS:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
        spec = importlib.util.spec_from_file_location("yb_sysreq_" + name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _APP_MODS[name] = mod
    return _APP_MODS[name]


def _i18n():
    return _load_app("i18n")


def which_abs(name):
    """程序查找走智能体适配层同一个安全入口：PATH 只认绝对项，返回真实路径。"""
    return _load_app("agents")._exe(name)


def _default_run(argv):
    rc, out, tail, _truncated, _no_start = _load_app("agents")._cli_meta(argv, timeout=10, cap=4096)
    return subprocess.CompletedProcess(argv, rc, out, tail)


def _version_tuple(info):
    return tuple(int(x) for x in tuple(info)[:2])


def _node_major(text):
    m = re.search(r"v?(\d+)(?:\.\d+){0,2}", str(text or "").strip())
    return int(m.group(1)) if m else 0


def tzdata_error():
    """tzdata 不可用的原因；可用返回空串。ZoneInfo 只从实例时区入口碰。"""
    return _load_app("tz").system_tzdata_error()


def os_id(path="/etc/os-release"):
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("ID="):
                return line.split("=", 1)[1].strip().strip('"').lower()
    return ""


def problems(which=None, run=None, plat=None, pyver=None, tz_ok=None):
    """开工前必须满足的系统前提。Node 一律不在这里挡：缺了或太旧都退回 lark-cli，由 node_warnings 单独提示。"""
    which = which or which_abs
    plat = plat or _platform.system().lower()
    pyver = _version_tuple(pyver or sys.version_info)
    out = []
    if pyver < MIN_PYTHON:
        out.append({"kind": "python_old", "have": ".".join(str(x) for x in pyver), "need": ".".join(str(x) for x in MIN_PYTHON)})
    if plat == "linux":
        for cmd in ("git", "bwrap", "systemd-run"):
            if not which(cmd):
                out.append({"kind": "missing_cmd", "cmd": cmd})
        tz_err = tzdata_error() if tz_ok is None else ("" if tz_ok else "injected missing tzdata")
        if tz_err:
            out.append({"kind": "no_tzdata", "detail": tz_err})
    return out


def node_warnings(which=None, run=None):
    """Node 的提示项：缺失、太旧或跑不起来都只警告，不挡安装和升级。"""
    which = which or which_abs
    run = run or _default_run
    node = which("node")
    if not node:
        return [{"kind": "node_missing"}]
    try:
        r = run([node, "--version"])
    except Exception as e:
        return [{"kind": "node_unusable", "detail": str(e) or type(e).__name__}]
    text = (getattr(r, "stdout", "") or getattr(r, "stderr", "") or "").strip()
    major = _node_major(text) if getattr(r, "returncode", 1) == 0 else 0
    if major and major < MIN_NODE_MAJOR:
        return [{"kind": "node_old", "have": text, "need": str(MIN_NODE_MAJOR)}]
    if not major:
        return [{"kind": "node_unusable", "detail": text or "node --version failed"}]
    return []


def describe(lang, problem):
    """一条机器问题翻成人话；文案唯一来源是 app/i18n.py。"""
    i18n = _i18n()
    kind = problem.get("kind")
    if kind == "missing_cmd":
        return i18n.tr(lang, "sysreq.missing_cmd", cmd=problem.get("cmd", ""))
    if kind == "node_missing":
        return i18n.tr(lang, "sysreq.node_missing")
    if kind == "python_old":
        return i18n.tr(lang, "sysreq.python_old", have=problem.get("have", ""), need=problem.get("need", ""))
    if kind == "node_old":
        return i18n.tr(lang, "sysreq.node_old", have=problem.get("have", ""), need=problem.get("need", ""))
    if kind == "node_unusable":
        return i18n.tr(lang, "sysreq.node_unusable", detail=problem.get("detail", ""))
    if kind == "no_tzdata":
        return i18n.tr(lang, "sysreq.no_tzdata")
    raise ValueError("unknown system requirement problem: " + repr(problem))


def install_steps(lang, distro="", probs=None):
    """按实际缺的东西给安装步骤（不含“装好后重跑”）；deps.json 的依赖清单和开工前预检共用这一份，发行版不同装法不同。"""
    i18n = _i18n()
    distro = (distro or os_id()).lower()
    system = _platform.system().lower()
    probs = list(probs or [])
    packages = []
    for p in probs:
        if p.get("kind") == "missing_cmd":
            packages.append({"git": "git", "bwrap": "bubblewrap", "systemd-run": "systemd"}.get(p.get("cmd"), p.get("cmd", "")))
        elif p.get("kind") == "no_tzdata":
            packages.append("tzdata")
    packages = list(dict.fromkeys(x for x in packages if x))
    steps = []
    pyneed = next((p.get("need") for p in probs if p.get("kind") == "python_old"), "")
    if pyneed:
        steps.append(i18n.tr(lang, "sysreq.how_python", need=pyneed))
    if packages:
        if distro in ("debian", "ubuntu"):
            key = "sysreq.how_debian_pkgs"
        elif distro in ("rocky", "rhel", "centos", "fedora"):
            key = "sysreq.how_rhel_pkgs"
        elif system == "linux":
            key = "sysreq.how_linux_pkgs"
        else:
            key = ""
        if key:
            steps.append(i18n.tr(lang, key, packages=" ".join(packages)))
    return steps


def hint(lang, distro="", probs=None):
    """按实际缺的东西给装法；macOS 没做过矩阵验证就明说，不装懂。"""
    i18n = _i18n()
    distro = (distro or os_id()).lower()
    system = _platform.system().lower()
    if distro in ("macos", "darwin", "osx") or (not distro and system == "darwin"):
        return i18n.tr(lang, "sysreq.how_macos")
    steps = install_steps(lang, distro, probs)
    if steps:
        return i18n.tr(lang, "sysreq.how_retry", steps="；".join(steps) if lang == "zh" else "; ".join(steps))
    return i18n.tr(lang, "sysreq.how_generic")


def node_hint(lang):
    return _i18n().tr(lang, "sysreq.node_how")


def warning_sentence(lang="zh", probs=None):
    """Node 的一句提示；没有提示项返回空串。"""
    i18n = _i18n()
    probs = node_warnings() if probs is None else list(probs)
    if not probs:
        return ""
    sep = "；" if lang == "zh" else "; "
    return i18n.tr(lang, "sysreq.warning", problems=sep.join(describe(lang, p) for p in probs), how=node_hint(lang))

def sentence(lang="zh", probs=None, distro=""):
    """一句人话：缺什么/什么太旧 + 怎么装。没有问题返回空串。"""
    i18n = _i18n()
    probs = problems() if probs is None else list(probs)
    if not probs:
        return ""
    sep = "；" if lang == "zh" else "; "
    return i18n.tr(lang, "sysreq.fail", problems=sep.join(describe(lang, p) for p in probs), how=hint(lang, distro, probs))
