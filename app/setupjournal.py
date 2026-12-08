#!/usr/bin/env python3
"""换入日志：把生成的文件换进实例这件事的唯一事务记录，也是按它回滚的唯一办法。

Input:  实例目录、实例里的 .yb-setup-journal.json；每条记 final（最终路径）、bak（备份，原来没有的是 None）、
        kind（file/link/dir 是原来的是什么，None 是原来没有，newdir 是这次新建的上级目录）、done（换没换）、
        tmp（切软链时先建出来的临时名，只有 current 这一条有）
Output: recover() 按日志把实例回滚到换入前；全部还原才删日志，有没还原的留着下次再试；
        leftover_lines() 只读：日志还在就是上次安装/升级没收尾，说清哪些文件可能是新旧混的、怎么办（/status 和启动后给主人的第一条消息）
Pos:    scripts/setup.py 写；scripts/setup.py、scripts/scaffold.py 拿到实例锁之后调 recover()，
        服务单元的 ExecStartPre 调 scripts/recover_install.py（起 bridge 之前）；bridge 启动后读到残留日志调 leftover_lines()
        回滚只用 rename 把备份换回去，不复制（备份和实例在同一个文件系统）：磁盘满的时候也还原得回去
"""
import json, os, shutil

NAME = ".yb-setup-journal.json"


def path(inst):
    return os.path.join(inst, NAME)


def read(inst):
    """实例里的换入日志；没有返回 None，读不了或形状不对返回带 broken 的空壳。"""
    try:
        with open(path(inst), encoding="utf-8") as f: d = json.load(f)
    except FileNotFoundError: return None   # 没有换入日志：上次安装收尾干净，没东西要回滚（登记在静默兜底棘轮里）
    except (OSError, ValueError): return {"broken": True, "entries": []}
    return d if isinstance(d, dict) and isinstance(d.get("entries"), list) else {"broken": True, "entries": []}


def same(a, b):
    """两份是不是同一个东西：同一个 inode、内容一样的普通文件，或者指向一样的软链（不跟着软链走）。"""
    if os.path.islink(a) or os.path.islink(b):
        return os.path.islink(a) and os.path.islink(b) and os.readlink(a) == os.readlink(b)
    if not (os.path.isfile(a) and os.path.isfile(b)): return False
    if os.path.samefile(a, b): return True   # 比不了就抛出去：调用方把这一条按没还原报给主人，不猜“不一样”然后动手
    if os.path.getsize(a) != os.path.getsize(b): return False
    with open(a, "rb") as fa, open(b, "rb") as fb: return fa.read() == fb.read()


def is_tree(p):
    return os.path.isdir(p) and not os.path.islink(p)


def drop(p):
    """拿掉这一条：目录整个删，其余（普通文件、软链）只删这一层。"""
    if is_tree(p): shutil.rmtree(p)
    elif os.path.lexists(p): os.unlink(p)


def rollback(entries, problem):
    """按日志倒着还原。还原不了的那一条绝不删，交给 problem(entry, why)；why 是 backup_missing 或一句异常。
    返回没还原的 (entry, why)。只动得了 rename 和 unlink：磁盘满的时候也走得通。"""
    left = []
    for e in reversed(entries):
        final, bak, kind = e.get("final"), e.get("bak"), e.get("kind")
        try:
            if e.get("tmp") and os.path.lexists(e["tmp"]):   # 切软链那一下被杀在“建出临时名”和“rename”之间：临时名跟着这一条还原
                os.unlink(e["tmp"])
            if kind == "newdir":                    # 已经不在了就是回滚后该有的样子；删不掉（里面还有别的东西）抛出去，按没还原报给主人
                if os.path.lexists(final): os.rmdir(final)
            elif bak is None:                        # 这次放进来的：拿掉
                if os.path.lexists(final): drop(final)
            elif not os.path.lexists(bak):
                problem(e, "backup_missing"); left.append((e, "backup_missing"))
            elif kind == "dir":
                if os.path.lexists(final): drop(final)
                os.rename(bak, final)
            elif same(bak, final):
                continue                             # 还没换到它：不动，连 inode 都不变
            else:
                if is_tree(final): shutil.rmtree(final)
                os.rename(bak, final)
        except OSError as x:
            why = f"{type(x).__name__}: {x}"
            problem(e, why); left.append((e, why))
    return left


def recover(inst, say, warn, tr):
    """实例里有上次被打断的换入留下的日志：先按它把实例回滚到换入前，再谈别的。
    say 收进度，warn 收没还原的每一条，tr(key, **kw) 翻译。返回 (这次有没有回滚, 没还原的条数)；
    没还原的条数不是 0 时日志留着，下次启动还会再试。"""
    j = read(inst)
    if not j: return 0, 0
    if j.get("broken"):
        warn(tr("setup.journal_broken", path=path(inst)))
        return 1, 1
    undone = sum(1 for e in j["entries"] if isinstance(e, dict) and e.get("done"))
    say(tr("setup.journal_found", n=undone, path=path(inst)))
    def problem(e, why):
        warn(tr("setup.rollback_failed", path=e.get("final"), why=tr("setup.rollback_backup_missing") if why == "backup_missing" else why))
    entries = [e for e in j["entries"] if isinstance(e, dict)]
    left = rollback(entries, problem)
    if left:
        warn(tr("setup.journal_left", n=len(left), journal=path(inst), backup=j.get("backup") or ""))
        return 1, len(left)
    try: os.unlink(path(inst))
    except OSError as x:
        warn(tr("setup.rollback_failed", path=path(inst), why=f"{type(x).__name__}: {x}"))
        return 1, 1
    say(tr("setup.journal_recovered", n=undone))
    return 1, 0


def leftover_lines(inst, tr):
    """实例里还留着换入日志（服务启动前的回滚没还原干净，服务单元的 ExecStartPre 带 - 不挡启动）：一条一行说清
    上次安装/升级没收尾、哪些文件可能是新旧混的（已换入的是新的，没换到的还是旧的）、怎么办。
    只读：不回滚、不拿实例锁，那是拿着锁的向导、scaffold 和 recover_install 的事。没有日志返回空列表。"""
    j = read(inst)
    if not j: return []
    if j.get("broken"): return [tr("setupjournal.startup_broken", path=path(inst))]   # 读不了日志：哪些换过查不出来，也照样说清是没收尾、怎么办
    def shown(e):
        rel = os.path.relpath(e["final"], inst)
        return e["final"] if rel.startswith("..") else rel
    ents = [e for e in j["entries"] if isinstance(e, dict) and isinstance(e.get("final"), str)]
    swapped = [shown(e) for e in ents if e.get("done")]
    out = [tr("setupjournal.startup_head", path=path(inst))]
    if swapped: out.append(tr("setupjournal.startup_swapped", n=len(swapped), files=", ".join(swapped)))
    old = [shown(e) for e in ents if not e.get("done")]
    if old: out.append(tr("setupjournal.startup_old", n=len(old), files=", ".join(old)))
    return out + [tr("setupjournal.startup_how", backup=j.get("backup") or "")]
