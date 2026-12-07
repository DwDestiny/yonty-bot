"""钩子入口的失败关闭兜底：内部异常不吐 traceback 退出 1，统一拦下。

Input:  各钩子安装后的 sys.excepthook
Output: 未捕获异常时 stderr 写清异常类型，exit 2
Pos:    app/hooks 下各护栏入口共用；只兜未捕获异常，钩子自己写的 sys.exit 不受影响
"""
import os, sys


def install(label="护栏"):
    """本进程之后未捕获的异常都按拦下处理。用 os._exit：异常链和解释器收尾不能再把它变回 1。"""
    def uncaught(exc_type, exc, tb):
        msg = f"{label}没跑成（{exc_type.__name__}: {exc}），按拦下处理。\n"
        try: os.write(2, msg.encode("utf-8", "replace"))
        except OSError: os._exit(2)
        os._exit(2)
    sys.excepthook = uncaught
