"""钩子入口的失败关闭兜底：内部异常不吐 traceback 退出 1，统一拦下；给各护栏用的 heredoc 剥正文入口。

Input:  各钩子安装后的 sys.excepthook；heredoc_free 收 Bash 的命令文字
Output: 未捕获异常时 stderr 写清异常类型，exit 2；heredoc_free 给出只判命令本身的文字
Pos:    app/hooks 下各护栏入口共用；只兜未捕获异常，钩子自己写的 sys.exit 不受影响
"""
import importlib.util, json, os, sys


def _i18n():
    """实例根目录的 i18n.py；读不到就交给调用方的固定英文兜底，不能让兜底本身再抛。"""
    base = os.path.dirname(os.path.realpath(__file__))
    path = os.path.join(os.path.dirname(base), "i18n.py")
    spec = importlib.util.spec_from_file_location("yb_hook_failclosed_i18n", path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


_WFPATH = []


def _wfpath():
    """实例根目录的 wfpath.py 按文件路径取一次；读不到记成 None（heredoc_free 按切不开处理，只会多拦）。"""
    if not _WFPATH:
        try:
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "wfpath.py")
            spec = importlib.util.spec_from_file_location("yb_hook_failclosed_wfpath", path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _WFPATH.append(m)
        except Exception: _WFPATH.append(None)
    return _WFPATH[0]


def heredoc_free(cmd):
    """护栏判 Bash 命令行用的文字：行末 heredoc（<<EOF … EOF）的正文是交给程序的标准输入，不是命令，先剥掉，只判命令本身
    （交回、进展、提交说明的正文里常提到 claude、配置目录、私密路径，不是在做它）。判法只有一份：实例的 wfpath.cut_heredocs，
    五家（Claude Code、agy、Devin、Pi、ZCode）走的是同一串护栏，每个看命令行的钩子都先过这里。切不开的（没有结束标记、bash 会展开的、
    交给 shell 这类拿标准输入当程序跑的命令的）原样返回、照旧整段判；实例的 wfpath.py 读不到也原样返回，只会多拦。"""
    w = _wfpath()
    return w.cut_heredocs(cmd)[0] if w else str(cmd or "")


def _lang():
    try:
        with open(os.environ.get("FCB_CONFIG") or "", encoding="utf-8") as f: lang = json.load(f).get("language", "zh")
    except BaseException: lang = "zh"
    return lang if lang in ("zh", "en") else "zh"


def _fixed(label):
    try:
        m, lang = _i18n(), _lang()
        return m.tr(lang, "hook.failclosed.fixed", label=label or m.tr(lang, "hook.label"))
    except BaseException:
        return "guard did not run; blocked.\n"


def _message(label, exc_type, exc):
    try:
        detail = str(exc)   # str() 自己再抛时交给外层 except，改写固定文字
        error = getattr(exc_type, "__name__", "Exception") + (": " + detail if detail else "")
        m, lang = _i18n(), _lang()
        return m.tr(lang, "hook.failclosed.detail", label=label or m.tr(lang, "hook.label"), error=error)
    except BaseException:
        return _fixed(label)


def install(label=""):
    """本进程之后未捕获的异常都按拦下处理。写原因自己再出错也只写固定文字；退出码永远是 2。"""
    def uncaught(exc_type, exc, tb):
        try: msg = _message(label, exc_type, exc)
        except BaseException: msg = "guard did not run; blocked.\n"
        try: os.write(2, msg.encode("utf-8", "replace"))
        except BaseException: os._exit(2)
        os._exit(2)
    sys.excepthook = uncaught
