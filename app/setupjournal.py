#!/usr/bin/env python3
"""换入日志：把生成的文件换进实例这件事的唯一事务记录，也是按它回滚的唯一办法。

Input:  实例目录、实例里的 .yb-setup-journal.json；每条记 final（最终路径）、bak（备份，原来没有的是 None）、
        kind（file/link/dir 是原来的是什么，None 是原来没有，newdir 是这次新建的上级目录）、done（换没换）、
        sha（原来那份的内容指纹，替换的条目才有）、restored（回滚时已经还原过）、
        tmp（切软链时先建出来的临时名，只有 current 这一条有）
Output: recover() 先核对整份日志（白名单：顶层和每条的每个字段，必选和可选的，都按固定的类型和取值核；有不认识的字段、类型不对
        就是不合格；全在动任何文件之前做完，回滚里不再出类型错误）：有一处不合格就按损坏处理，一个文件都不动；合格才按它把实例回滚到换入前，
        合格的还要过 through_links：回滚要经过的路径哪一级是软链（会动到实例外）也整份不动、日志留着；
        每还原一条记一笔，全部还原才删日志，有没还原的留着下次再试；日志自己的临时文件（写了一半的旧进度）在没有日志时和全部还原后清掉；
        leftover_lines() 只读：日志还在就是上次安装/升级没收尾，说清哪些文件可能是新旧混的、怎么办（/status 和启动后给主人的第一条消息）
Pos:    scripts/setup.py 写；scripts/setup.py、scripts/scaffold.py 拿到实例锁之后调 recover()，
        服务单元的 ExecStartPre 调 scripts/recover_install.py（起 bridge 之前）；bridge 启动后读到残留日志调 leftover_lines()
        回滚只用 rename 把备份换回去，不复制（备份和实例在同一个文件系统）：磁盘满的时候也还原得回去。
        回滚自己被打断也认得出来：备份已经被上一次回滚用掉（rename 过去就没 bak 了）而实例里的内容和 sha 一样，就是已经还原过
        已知存量（不归自动更新批）：还原时删换下来的目录（drop、拿备份换回文件那一步）还直接用 shutil.rmtree，没走 fsio.rmdir_under（删版本目录用的安全入口）
"""
import hashlib, importlib.util, json, os, re, shutil, stat, sys

NAME = ".yb-setup-journal.json"
REPLACE = ("file", "link", "dir")   # 替换原来的东西；None 是原来没有（这次新放进来的），newdir 是这次新建的上级目录
TOP = frozenset(("inst", "backup", "entries"))           # 日志顶层认识的字段
ENTRY = frozenset(("final", "kind", "bak", "whole", "sha", "done", "restored", "tmp"))   # 条目里认识的字段；whole/sha 替换和新增的才有，tmp 只有 current 那一条有
BOOLS = ("done", "restored", "whole")                     # 这几个只认 true/false
SHA = re.compile(r"(tree:)?[0-9a-f]{64}|link:.+")         # digest() 给得出的三种样子：文件、目录树、软链
_FSIO = _OWN_TMP = None


def path(inst):
    return os.path.join(inst, NAME)


def _norm(p):
    return os.path.normpath(os.path.abspath(os.path.expanduser(p)))


def own_backup_dir(inst, backup):
    """backup 是不是这个实例的备份目录：暂存目录是实例旁边的 .<名字>.yb-setup-*，或者实例里面的 .yb-setup-*（实例自己是挂载点时），
    备份在它下面的 backup/。只比路径，不要求它还在（日志不合格的时候备份目录早就没了也照样判）。"""
    name = os.path.basename(str(inst).rstrip(os.sep)) or "inst"
    holder, base = os.path.split(_norm(backup))
    if base != "backup": return False
    parent, made = os.path.split(holder)
    def same_dir(a, b): return a == b or os.path.realpath(a) == os.path.realpath(b)   # 两边写法不一样（软链、相对路径）时比真实路径
    return (made.startswith(f".{name}.yb-setup-") and same_dir(parent, os.path.dirname(_norm(inst)))) or \
           (made.startswith(".yb-setup-") and same_dir(parent, _norm(inst)))


def _abs(p):
    return isinstance(p, str) and bool(p) and os.path.isabs(p)


def _inside(p, top):
    """p（已经规整过）在 top 下面，不是 top 自己。"""
    return p != top and os.path.commonpath([p, top]) == top


def bad_top(j):
    """日志顶层不合格的地方：(0, "", "top", 哪些字段)。顶层只认 inst、backup、entries，inst 和 backup 要是非空的字符串。"""
    wrong = sorted(set(j) - TOP) + [k for k in ("inst", "backup") if not (isinstance(j.get(k), str) and j[k])]
    return [(0, "", "top", ", ".join(wrong))] if wrong else []


def bad_entries(j, inst):
    """日志里不合格的条目：(第几条, 哪个路径, 原因的后半截（拼在 setup.journal_bad_ 后面), 说的是哪个字段)。空列表就是条目都合格。
    白名单，整份校验，动任何文件之前做完：条目里只认 ENTRY 这几个字段，多出来的、类型不对的、取值不对的都不合格。
    每条都要有明确的 kind：None 是这次新放进来的，不带备份；file/link/dir 是替换原来的，bak 必须是本实例备份目录里的一个绝对路径；
    newdir 是这次新建的上级目录。done/restored/whole 只认 true/false；sha 只认 digest() 给得出的样子；tmp 只认本实例里面的一个绝对路径，
    而且只有 current 那一条可以有。不合格的日志会把实例弄坏（比如 bak 坏成 null 时把被替换的文件当成新增的删掉，
    restored 写成 "yes" 时没还原的就当还原过了，tmp 写成数字时回滚到一半才抛类型错误），所以有一条不合格整份都不信。"""
    backup, own, bad, top = j.get("backup"), False, [], _norm(inst)
    if isinstance(backup, str) and backup: own = own_backup_dir(inst, backup)
    for n, e in enumerate(j["entries"], 1):
        why = field = None
        if not isinstance(e, dict): why = "entry"
        elif not _abs(e.get("final")): why = "final"
        elif "kind" not in e or (e["kind"] is not None and e["kind"] != "newdir" and e["kind"] not in REPLACE): why = "kind"
        else:
            new, kind = e["kind"] in (None, "newdir"), e["kind"]
            current = _norm(e["final"]) == os.path.join(top, "current")
            allowed = {"final", "kind", "bak", "done", "restored"} | (set() if kind == "newdir" else {"whole", "sha"}) | ({"tmp"} if current else set())
            extra = sorted(set(e) - allowed)
            if extra: why, field = "field", ", ".join(extra)
            elif [k for k in BOOLS if k in e and type(e[k]) is not bool]: why, field = "bool", ", ".join(k for k in BOOLS if k in e and type(e[k]) is not bool)
            elif new and e.get("bak") is not None: why = "new"
            elif kind is None and e.get("sha") is not None: why, field = "field", "sha"
            elif kind in REPLACE and not _abs(e.get("bak")): why = "bak"
            elif kind in REPLACE and not (own and os.path.dirname(_norm(e["bak"])) == _norm(backup)): why = "bakdir"
            elif kind in REPLACE and "sha" in e and not (isinstance(e["sha"], str) and SHA.fullmatch(e["sha"])): why = "sha"
            elif "tmp" in e and not (_abs(e["tmp"]) and _inside(_norm(e["tmp"]), top) and _norm(e["tmp"]) != _norm(e["final"])): why = "tmp"
        if why: bad.append((n, e.get("final") if isinstance(e, dict) else e, why, field))
    return bad


def bad_lines(j, tr):
    """不合格的地方一条一句：第几条、哪个路径、为什么（说得出字段的说上是哪个字段）；顶层的问题说整份不合格。"""
    out = []
    for n, p, why, f in j.get("bad", []):
        if why == "top": out.append(tr("setup.journal_top_bad", why=tr("setup.journal_bad_top", field=f)))
        else: out.append(tr("setup.journal_entry_bad", n=n, path=p, why=tr("setup.journal_bad_" + why, field=f) if f else tr("setup.journal_bad_" + why)))
    return out


def read(inst):
    """实例里的换入日志；没有返回 None，读不了、形状不对或者有不合格的地方返回带 broken 的空壳（不合格的在 bad 里）。
    校验是白名单、整份做：顶层（bad_top）和每条的每个字段（bad_entries）都在这里核完，调用方拿着合格的了才会去动文件。"""
    try:
        with open(path(inst), encoding="utf-8") as f: d = json.load(f)
    except FileNotFoundError: return None   # 没有换入日志：上次安装收尾干净，没东西要回滚（登记在静默兜底棘轮里）
    except (OSError, ValueError): return {"broken": True, "entries": []}
    if not (isinstance(d, dict) and isinstance(d.get("entries"), list)): return {"broken": True, "entries": []}
    bad = bad_top(d) + bad_entries(d, inst)
    return dict(d, broken=True, entries=[], bad=bad) if bad else d


def digest(p):
    """一份东西的内容指纹：软链是它指向的路径，普通文件是内容的 sha256，目录是里面每一样（按名字排）。
    换入前记下原来那份的 sha；回滚自己被打断时，备份已经用掉而实例里的这份指纹一样，就是已经还原过了。"""
    if os.path.islink(p): return "link:" + os.readlink(p)
    if not os.path.isdir(p):
        with open(p, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
    h = hashlib.sha256()
    def walk(p, rel):
        if os.path.islink(p): h.update(b"L" + rel.encode() + b"\0" + os.readlink(p).encode() + b"\0")
        elif os.path.isdir(p):
            h.update(b"D" + rel.encode() + b"\0")
            for n in sorted(os.listdir(p)): walk(os.path.join(p, n), f"{rel}/{n}")
        else:
            h.update(b"F" + rel.encode() + b"\0")
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    walk(p, "")
    return "tree:" + h.hexdigest()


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


def _fsio():
    """app/ 的 fsio，按文件路径取：向导、scaffold、recover_install、bridge 都是按路径加载本模块的，app/ 不在 sys.path 上。"""
    global _FSIO
    if _FSIO is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsio.py")
        st = os.stat(p)
        key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _FSIO = m
    return _FSIO


def own_tmp():
    """认日志自己的临时文件的正则：日志名.16 位十六进制，再加 fsio.write 的临时名结尾（fsio.write 写到一半、没换上去的那份）。
    结尾只在 fsio 里定，这里现取，不另写一遍。"""
    global _OWN_TMP
    if _OWN_TMP is None: _OWN_TMP = re.compile(re.escape(NAME) + r"\.[0-9a-f]{16}" + re.escape(_fsio().TMP_TAIL))
    return _OWN_TMP


def os_why(x):
    """给人看的系统调用原因：errno 文字，不拼异常类名；类名由调用方写进日志。"""
    return x.strerror or str(x) or "system call failed"


def save(inst, j):
    """把日志原子地重写一遍（只经 fsio.write_json）：还原一条记一笔。"""
    _fsio().write_json(path(inst), j)


def marker(inst, j, warn, tr):
    """给 rollback 用的 mark：还原一条记一笔。记不上（磁盘满）不影响已经还原的（下一次靠 sha 也认得出来），只说一声。"""
    def mark(e):
        e["restored"] = True
        try: save(inst, j)
        except OSError as x: warn(tr("setup.journal_not_saved", path=path(inst), why=os_why(x)))
    return mark


def rollback(entries, problem, mark=None):
    """按日志倒着还原，每还原一条调一次 mark(entry) 把这一笔记进日志。还原不了的那一条绝不删，交给 problem(entry, why)；
    why 是 backup_missing 或一句异常。返回没还原的 (entry, why)。只动得了 rename 和 unlink：磁盘满的时候也走得通。"""
    left = []
    for e in reversed([e for e in entries if not e.get("restored")]):   # 上一次回滚已经记下还原过了的，不再动
        final, bak, kind = e.get("final"), e.get("bak"), e.get("kind")
        try:
            if e.get("tmp") and os.path.lexists(e["tmp"]):   # 切软链那一下被杀在“建出临时名”和“rename”之间：临时名跟着这一条还原
                os.unlink(e["tmp"])
            if kind == "newdir":                    # 已经不在了就是回滚后该有的样子；删不掉（里面还有别的东西）抛出去，按没还原报给主人
                if os.path.lexists(final): os.rmdir(final)
            elif kind is None:                     # 这次放进来的（日志里明确 kind 是 None 才算）：拿掉
                if os.path.lexists(final): drop(final)
            elif not os.path.lexists(bak) and e.get("sha") and digest(final) == e["sha"]:
                pass                                 # 备份已经被上一次回滚用掉了（rename 过去就没 bak 了），实例里的这份就是原来那份：已经还原过了
            elif not os.path.lexists(bak):
                problem(e, "backup_missing"); left.append((e, "backup_missing")); continue
            elif kind == "dir":
                if os.path.lexists(final): drop(final)
                os.rename(bak, final)
            elif same(bak, final):
                pass                                 # 还没换到它：不动，连 inode 都不变
            else:
                if is_tree(final): shutil.rmtree(final)
                os.rename(bak, final)
            if mark: mark(e)                         # 还原了一条：先记进日志再动下一条，中间被杀下次靠 sha 和这一笔接着还原
        except OSError as x:
            why = os_why(x)
            problem(e, why); left.append((e, why))
    return left


def clear_tmp(inst):
    """清掉日志自己的临时文件（own_tmp() 那种名字的：fsio.write 写到一半、还没换上去的旧进度）。日志本身才是唯一依据，这些半截的没有用处，
    可以删。只删这一种名字的普通文件，别的不碰。返回 (删掉的路径, 没删掉的 (路径, 原因))：删不掉不算回滚没还原，说一声就行。
    调用方都拿着实例锁（向导、scaffold、recover_install），没有别人正写着日志。"""
    removed, left, own = [], [], own_tmp()
    try: names = os.listdir(inst)
    except OSError as x: return removed, [(path(inst), os_why(x))]
    for n in names:
        p = os.path.join(inst, n)
        if not own.fullmatch(n) or os.path.islink(p) or not os.path.isfile(p): continue
        try: os.unlink(p)
        except OSError as x: left.append((p, os_why(x)))
        else: removed.append(p)
    return removed, left


def _through_level(fd, parts, shown, link_leaf):
    """从已经打开的根目录 fd 一级一级往下看 parts：任何一级是软链就返回 (这一级的完整路径, 它指向哪里)，没有返回 None。
    link_leaf：最后一级是软链算不算问题（这一条本来就是软链、或这次新放进来的就是软链时不算：回滚只动链接自己，不跟着走）。
    哪一级不在了、或该是目录的一级不是目录：回滚到那里自己会停，不经软链，返回 None。别的读不了（没权限这种）照常抛出去，
    由调用方按“没能核”处理，不当作没有软链。只读，不动盘上的东西。"""
    fd = os.dup(fd)
    try:
        for n, part in enumerate(parts):
            if part not in os.listdir(fd): return None     # 这一级不在了：回滚到那里自己会停。存在性看目录清单，stat 自己出错照常抛（同 wfpath._lstat_at）
            st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode):
                return None if n == len(parts) - 1 and link_leaf else (shown + part, os.readlink(part, dir_fd=fd))
            if not stat.S_ISDIR(st.st_mode): return None
            nxt = os.open(part, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), dir_fd=fd)
            os.close(fd); fd, shown = nxt, shown + part + os.sep
        return None
    finally: os.close(fd)


def through_links(inst, j):
    """按这份（已经合格的）日志回滚要经过的每条路径，从实例根一级一级看下去（_through_level）：回滚和删除都按路径做，
    哪一级是软链就会动到实例外。返回 [(卡在哪一级, 它指向哪里)]，去重；空列表就是哪条都不经软链，可以放心回滚。
    查的是回滚会碰的：每条的 final 和 tmp（实例里面的从实例根往下看；实例外面的——自定义的凭据路径——从 / 往下看），
    以及备份所在的那两级（实例旁边或实例里面的暂存目录、它下面的 backup/）。实例根上面的级别不在此列（macOS 的 /var、/tmp 自己就是软链）。
    已经还原过的条目（restored）回滚不再碰，不查。只读。要看的路径看不了（打不开、没权限）照常抛 OSError：调用方按“没能核”处理，不当成没有软链。"""
    top = _norm(inst)
    root = os.open(inst, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    parts = lambda rel: [x for x in rel.split(os.sep) if x and x != "."]
    out = []
    def look(fd, rel, shown, link_leaf):
        hit = _through_level(fd, parts(rel), shown, link_leaf)
        if hit and hit not in out: out.append(hit)
    try:
        for e in j["entries"]:
            if not isinstance(e, dict) or e.get("restored") or not _abs(e.get("final")): continue
            link_leaf = e.get("kind") in (None, "link")     # 这次放进来的就是软链（current、指向 current/ 的那几个）：回滚只拿掉链接自己
            for key in ("final", "tmp"):
                p = e.get(key)
                if not _abs(p): continue
                p = _norm(p)
                if _inside(p, top): look(root, os.path.relpath(p, top), top + os.sep, link_leaf)
                else:                                           # 实例外面的路径：和向导换入前一样，从 / 一级一级看
                    fd = os.open(os.sep, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                    try: look(fd, p.lstrip(os.sep), os.sep, link_leaf)
                    finally: os.close(fd)
            bak = e.get("bak")
            if not _abs(bak): continue
            holder = os.path.dirname(os.path.dirname(_norm(bak)))
            if _inside(holder, top): look(root, os.path.join(os.path.relpath(holder, top), "backup"), top + os.sep, False)
            else:                                               # 实例旁边的暂存目录：它和它下面的 backup/ 两级逐级看（暂存目录自己成了软链也算）；它的上级在实例根上面，按路径打开
                pfd = os.open(os.path.dirname(holder), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try: look(pfd, os.path.join(os.path.basename(holder), "backup"), os.path.dirname(holder) + os.sep, False)
                finally: os.close(pfd)
        return out
    finally: os.close(root)


def recover(inst, say, warn, tr):
    """实例里有上次被打断的换入留下的日志：先核对，再按它把实例回滚到换入前，再谈别的。
    say 收进度，warn 收没还原的每一条，tr(key, **kw) 翻译。返回 (这次有没有回滚, 没还原的条数)；
    没还原的条数不是 0 时日志留着，下次启动还会再试；日志不合格（损坏）也是这样，但一个文件都不动。
    日志自己的临时文件（写了一半的旧进度）在没有日志的时候和全部还原之后清掉；日志不合格、没还原干净的场合一个文件都不动，它们也留着。"""
    def sweep():
        for p, why in clear_tmp(inst)[1]: warn(tr("setup.journal_tmp_left", path=p, why=why))
    j = read(inst)
    if not j:
        sweep()
        return 0, 0
    if j.get("broken"):
        if not j.get("bad"):
            warn(tr("setup.journal_broken", path=path(inst)))
            return 1, 1
        warn(tr("setup.journal_corrupt", path=path(inst), n=len(j["bad"])))
        for line in bad_lines(j, tr): warn(line)
        return 1, len(j["bad"])
    undone = sum(1 for e in j["entries"] if isinstance(e, dict) and e.get("done"))
    say(tr("setup.journal_found", n=undone, path=path(inst)))
    try: links = through_links(inst, j)
    except OSError as x:                                       # 要核的路径看不了：不当作没有软链，同样整份不动
        warn(tr("setup.journal_link_check_failed", path=path(inst), why=os_why(x))); return 1, 1
    if links:                                       # 按日志回滚要经过软链：会动到实例外，整份不动（日志和备份都留着），把卡在哪一级说清
        for where, target in links: warn(tr("setup.journal_link", path=where, target=target))
        warn(tr("setup.journal_link_how", n=len(links)))
        return 1, len(links)
    def problem(e, why):
        warn(tr("setup.rollback_failed", path=e.get("final"), why=tr("setup.rollback_backup_missing") if why == "backup_missing" else why))
    left = rollback(j["entries"], problem, marker(inst, j, warn, tr))
    if left:
        warn(tr("setup.journal_left", n=len(left), journal=path(inst), backup=j.get("backup") or ""))
        return 1, len(left)
    try: os.unlink(path(inst))
    except OSError as x:
        warn(tr("setup.rollback_failed", path=path(inst), why=os_why(x)))
        return 1, 1
    sweep()
    say(tr("setup.journal_recovered", n=undone))
    return 1, 0


def leftover_lines(inst, tr):
    """实例里还留着换入日志（服务启动前的回滚没还原干净，服务单元的 ExecStartPre 带 - 不挡启动）：一条一行说清
    上次安装/升级没收尾、哪些文件可能是新旧混的（已换入的还是新的，没换到的和已经还原回去的是旧的）、怎么办。
    只读：不回滚、不拿实例锁，那是拿着锁的向导、scaffold 和 recover_install 的事。没有日志返回空列表。"""
    j = read(inst)
    if not j: return []
    if j.get("bad"): return [tr("setupjournal.startup_corrupt", path=path(inst), why=" ".join(bad_lines(j, tr)))]
    if j.get("broken"): return [tr("setupjournal.startup_broken", path=path(inst))]   # 读不了日志：哪些换过查不出来，也照样说清是没收尾、怎么办
    def shown(e):
        rel = os.path.relpath(e["final"], inst)
        return e["final"] if rel.startswith("..") else rel
    ents = [e for e in j["entries"] if isinstance(e, dict) and isinstance(e.get("final"), str)]
    swapped = [shown(e) for e in ents if e.get("done") and not e.get("restored")]
    out = [tr("setupjournal.startup_head", path=path(inst))]
    for where, target in through_links(inst, j): out.append(tr("setup.journal_link", path=where, target=target))   # 启动前是因为要经过软链才没回滚的：原因也说清
    if swapped: out.append(tr("setupjournal.startup_swapped", n=len(swapped), files=", ".join(swapped)))
    old = [shown(e) for e in ents if not e.get("done") or e.get("restored")]
    if old: out.append(tr("setupjournal.startup_old", n=len(old), files=", ".join(old)))
    return out + [tr("setupjournal.startup_how", backup=j.get("backup") or "")]
