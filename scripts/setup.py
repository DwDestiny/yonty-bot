#!/usr/bin/env python3
"""命令行上手向导：交互模式和 --answers 非交互模式走同一套步骤。

Input:  答案 JSON、终端输入、PATH 里的智能体和 IM 命令行；测试可注入 im_validator、scaffold_runner、dep_which
Output: 实例目录里的 config.json、凭据文件（0600，经 app/fsio.py）、scaffold 生成的实例、state/runtime.json 的主控选择；
        飞书的应用配置在实例自己的 lark-cli 目录里（state/lark-cli/，起 lark-cli 时用 LARKSUITE_CLI_CONFIG_DIR、LARKSUITE_CLI_DATA_DIR 指过去，lark-cli 自己写、
        换入之后才写），用户级的 ~/.lark-cli 不读不写；IM 校验是注入的（im_validator、YB_SETUP_IM_CHECK、validate_im 替身）时向导不起 lark-cli；
        这些都先生成到实例旁的暂存目录（0700，凭据不进去），全部成功再逐个换进实例：先在实例里写换入日志，current 留到最后才原子地切，
        中途失败或被杀都按日志只用 rename 还原；服务每次启动前也按它回滚（scripts/recover_install.py）；
        已有实例在换入之前一个字节不动。装完后再清旧 release（Wizard.clean_releases）：scaffold 建成的只留最近 5 个，current 指着的和这次之前它指的那个不删，删不掉不影响生成、只在输出里说一句。
        向导不处理软链接：除了 scaffold 自己建的（current、指向 current/… 的代码和钩子），实例里有别的软链接就在开工前拒掉；
        state/ 里向导不碰的条目和 _tmp、node_modules、chat-ws 里面的不查（见 Wizard.link_check）。
        凭据路径（企微等，实例里、实例外都算）必须是绝对路径、任何一段都不是 . 或 ..，预检和写入用同一个路径字面：带 . 或 .. 的开工前就拒，让主人改 config.json。
        向导和 scaffold 锁实例目录本身，拿不到就是另一个安装/升级正在跑
Pos:    scripts/ 下的安装入口；发现复用 app/agents.py，体检复用 app/upgrade.py 的 missing_deps（门面：按 __all__ 绑定 5 个 setup_*.py 部件，对外符号与测试 monkeypatch 照旧）

用法:   python3 scripts/setup.py [--answers answers.json]
        --answers 也可以直接给一段不含 secret 的 JSON；带 secret 只收文件或 stdin。答案键见 docs/quickstart.md；嵌套在 steps、im、credentials、instance 下的同名键也认。
"""
import copy
import fcntl
import getpass
import importlib.util
import json
import locale
import os
import re
import shutil
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
MISSING = object()
SECRET_KEYS = ("app_secret", "bot_secret", "secret")


def load_app(name, unique=""):
    path = os.path.join(APP, name + ".py")
    spec = importlib.util.spec_from_file_location("yb_setup_" + name + unique, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


i18n = load_app("i18n")
fsio = load_app("fsio")
upgrade = load_app("upgrade")
sysreq = load_app("sysreq")
journal = load_app("setupjournal")
wfpath = load_app("wfpath")   # 逐级 dir_fd 写入助手：向导直接写进实例的文件（凭据）和换入时的 rename 都从这里走，父目录任何一级是软链、现有文件有硬链接都拒

# 测试注入点：monkeypatch 这个全局函数即可把真实飞书/企微换成本地假 IM。
# 形状：validate_im(channel, credentials, context) -> bool | (ok, message) | {"ok": bool, "message": str, "data": dict}
validate_im = None

_SCAFFOLD_LINKS = None


# ---------- 拆出去的模块：只放代码，经 su 现取本门面的全局名字；绑回本模块，别处照旧用 setup.名字 ----------
class _Owner:
    """拆出去的部件经它读写门面的全局名字。测试和热替换改的是门面的名字，部件每次现取，看到的是同一份。"""
    def __init__(self, g): object.__setattr__(self, "_g", g)
    def __getattr__(self, k):
        try: return self._g[k]
        except KeyError: raise AttributeError(k) from None
    def __setattr__(self, k, v): self._g[k] = v


def _part(name):
    here = os.path.dirname(os.path.abspath(__file__))
    sp = importlib.util.spec_from_file_location(f"{name}_" + uuid.uuid4().hex[:8], os.path.join(here, name + ".py"))
    m = importlib.util.module_from_spec(sp); m.su = _Owner(globals()); sp.loader.exec_module(m); return m


def _bind(m):
    for n in m.__all__: globals()[n] = getattr(m, n)


_bind(_part("setup_answers"))
_bind(_part("setup_im_probe"))
_bind(_part("setup_steps"))
_bind(_part("setup_apply"))
_bind(_part("setup_checks"))


class Wizard(WizardAnswersMixin, WizardImProbeMixin, WizardStepsMixin, WizardApplyMixin, WizardChecksMixin):
    """向导：步骤、探测、落盘和检查按 setup_*.py 部件拆分，全局名字和测试注入都经 su 现取门面这一份。"""
    pass

__all__ = [
    'ROOT', 'APP', 'MISSING', 'SECRET_KEYS', 'load_app', 'i18n', 'fsio', 'upgrade',
    'sysreq', 'journal', 'wfpath', 'validate_im', '_SCAFFOLD_LINKS', 'tr', 'tr_pair', 'StepFailure',
    'StepAbort', 'AnswerBook', 'load_answers', 'json_kind', 'parse_answers', 'answer_shape', 'answer_type_errors', 'answers_have_secret',
    'secret_forms', 'plain_error', 'redact', 'redact_obj', 'json_diff', 'WizardAnswersMixin', 'load_im_checker', 'call_validator',
    'norm_validation', 'WizardImProbeMixin', 'WizardStepsMixin', 'WizardApplyMixin', 'scaffold_links', 'WizardChecksMixin', 'Wizard', 'run',
    'warn_answers_file_mode', 'main',
]

def run(answers=None, **kw):
    """给测试和嵌入调用：answers 是 dict；im_validator(channel, creds, context) 可注入本地假 IM。"""
    for alias in ("validator", "im_validate", "validate_im"):
        if alias in kw and "im_validator" not in kw: kw["im_validator"] = kw.pop(alias)
    kw.setdefault("interactive", False)
    wiz = Wizard(answers=answers or {}, **kw)
    return wiz.run()

def warn_answers_file_mode(path, answers):
    """--answers 文件权限宽于 0600 时提醒；不拦安装。读不了权限就不猜。"""
    try: mode = stat.S_IMODE(os.stat(os.path.expanduser(path)).st_mode)
    except OSError: return
    if not mode & 0o077: return
    loc = str(AnswerBook(answers).peek("language", "language") or os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "").lower()
    lang = "en" if loc.startswith("en") else "zh"
    shown = os.path.expanduser(path)
    print(tr(lang, "setup.answers_mode_wide", path=shown, mode=format(mode, "04o"), command="chmod 600 " + shlex.quote(shown)), file=sys.stderr, flush=True)

def main(argv=None, **kw):
    import argparse
    p = argparse.ArgumentParser(description="Yonty Bot setup wizard")
    p.add_argument("--answers", help="JSON object or path to a JSON file")
    ns = p.parse_args(argv)
    answers_path = ""
    try:
        inline = False
        if ns.answers == "-":
            answers = parse_answers(sys.stdin.read())
        else:
            inline = bool(ns.answers and not os.path.exists(os.path.expanduser(ns.answers)))
            answers_path = ns.answers if ns.answers and not inline else ""
            answers = load_answers(ns.answers) if ns.answers else {}
    except ValueError as e:
        print("answers JSON invalid / 答案 JSON 不对: " + str(e), file=sys.stderr)
        return 2
    if inline and answers_have_secret(answers):
        print("answers secret refused inline / 行内 JSON 不收 secret：请写到文件再用 --answers 路径，或用 --answers - 从 stdin 喂", file=sys.stderr)
        return 2
    if answers_path: warn_answers_file_mode(answers_path, answers)
    try:
        wiz = Wizard(answers=answers, interactive=not ns.answers, **kw)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    result = wiz.run()
    return 0 if result.get("ok") else 1

if __name__ == "__main__":
    sys.exit(main())
