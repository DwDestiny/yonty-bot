#!/usr/bin/env python3
"""服务启动前把实例滚回上次换入之前的样子：实例里有换入日志就按日志回滚，写一行原因。

Input:  实例目录；实例里的 .yb-setup-journal.json（向导把生成的文件换进实例到一半被杀时留下的，格式见 app/setupjournal.py）
Output: 回滚后的实例（只用 rename 把备份换回去，每还原一条在日志里记一笔），全部还原才删日志；标准输出一行原因。没有日志什么都不说，退出码 0
        （日志自己的半截临时文件 .yb-setup-journal.json.<hex>.tmp 顺手清掉，清不掉的说一声）；
        全部还原退出码 0；有没还原的退出码 1，日志和备份都留着，下次向导或 scaffold 开头接着还原；
        日志有条目不合格（比如替换的条目 bak 坏成 null）：按损坏处理，一个文件都不动，退出码 1，原因写清，日志留着
        日志合格、但按它回滚要经过软链（回滚或删除要经过的路径里有一级是软链，会动到实例外的文件和目录）：整份不动，退出码 1，
        原因点名卡在哪一级、指向哪里，日志留着（setupjournal.recover 开头的 through_links，向导和 scaffold 开头的回滚同一处）
Pos:    scripts/scaffold.py 生成的 systemd 单元用 ExecStartPre 调它（起 bridge 之前）。只用标准库，不 import bridge：
        实例里的代码换到一半也跑得起来。向导和 scaffold 拿着同一把实例锁，锁被拿着时不碰日志（那是正在跑的安装自己的）
用法:   python3 scripts/recover_install.py <实例目录>
"""
import fcntl
import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_app(name):
    """只取仓库里 app/ 的纯标准库模块（setupjournal、i18n），按文件路径装，不走实例里的 current。"""
    spec = importlib.util.spec_from_file_location("yb_recover_" + name, os.path.join(ROOT, "app", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def instance_language(inst):
    """按实例 config.json 的 language 说；读不了、写得不对都用中文。"""
    try:
        with open(os.path.join(inst, "config.json"), encoding="utf-8") as f: cfg = json.load(f)
        return cfg.get("language") if isinstance(cfg, dict) and cfg.get("language") in ("zh", "en") else "zh"
    except (OSError, ValueError): return "zh"


def recover(inst, out):
    """返回退出码。拿到实例锁才回滚；另一个安装/升级正拿着锁时不动（换入日志是它的）。"""
    journal, i18n = load_app("setupjournal"), load_app("i18n")
    T = lambda key, **kw: i18n.tr(instance_language(inst), key, **kw)
    try: fd = os.open(inst, os.O_RDONLY)
    except OSError: return 0            # 实例目录都没有：不是这个脚本的事，服务自己会报
    try:
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(T("setup.lock_busy", instance=inst), file=out, flush=True); return 0
        except OSError: pass            # 这种文件系统不支持锁
        j = journal.read(inst)
        if j and j.get("bad"):     # 日志有条目不合格：按损坏处理，一个文件都不动，日志留着
            print(T("setup.recover_corrupt", path=journal.path(inst), n=len(j["bad"]), why=" ".join(journal.bad_lines(j, T))), file=out, flush=True); return 1
        undone = sum(1 for e in (j or {}).get("entries", []) if isinstance(e, dict) and e.get("done"))
        notes = []
        found, left = journal.recover(inst, lambda _text: None, notes.append, T)
        if not found:
            if notes: print(" ".join(notes), file=out, flush=True)     # 没有日志时只会有一种：日志自己的临时文件没删掉（不影响实例，服务照常启动）
            return 0
        if left: print(T("setup.recover_left", path=journal.path(inst), n=left, why=" ".join(notes)), file=out, flush=True); return 1
        print(T("setup.recover_done", path=journal.path(inst), n=undone), file=out, flush=True)
        return 0
    finally: os.close(fd)


def main(argv=None, out=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__, file=sys.stderr); return 2
    return recover(os.path.abspath(os.path.expanduser(args[0])), out or sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
