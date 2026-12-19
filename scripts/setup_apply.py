"""落盘与换入：写配置/凭据、调 scaffold.py、暂存目录换入与回滚、旧 release 清理和生成收尾。

Input:  scripts/setup.py 注入的 su（门面上的全局名字：fsio、wfpath、journal、scaffold_links 等），用到时现取
Output: WizardApplyMixin（暂存、换入、回滚、凭据写入与生成步骤方法）；setup.py 按 __all__ 绑回
Pos:    scripts/setup.py 拆出来的落盘/换入部件；只放代码不放状态，全局名字都写成 su.X，测试 patch 门面即穿透
"""

class WizardApplyMixin:
    """apply 部件的方法；全局名字经 su 现取 scripts/setup.py 门面。"""

    STAGE_SKIP = ("logs", "node_modules", "inbox", "chat-ws", "_tmp")        # scaffold 不读、运行中还会变的目录：不拷进暂存

    STAGE_STATE = ("projects.json", "runtime.json", "cross_im_confirmed")    # state 里 scaffold 要读的几个文件

    STATE_FILES = STAGE_STATE + ("agents-models.json",)   # state 里向导会抄进暂存（STAGE_STATE）或读写（runtime.json、agents-models.json）的；凭据文件另点名

    KEEP_RELEASES = 5

    def open_stage(self, inst):
        """暂存目录和实例同名（服务文件按目录名起名），放在实例旁边的一个临时目录里，备份也在那里；换入就是同一个文件系统里的一次 rename。
        实例的上级目录建不出临时目录（只读），或者实例自己是挂载点、和上级不在同一个文件系统时，退而放在实例里面。
        建不出来就停在这里，实例还没动。"""
        name = su.os.path.basename(inst.rstrip(su.os.sep)) or "inst"
        parent = su.os.path.dirname(inst)
        try:
            # 实例自己是挂载点（和上级目录不在同一个文件系统）时 rename 换不进去：暂存只能放在实例里面
            if su.os.path.isdir(inst) and su.os.stat(parent).st_dev != su.os.stat(inst).st_dev: raise OSError("instance is a mount point")
            su.os.makedirs(parent, exist_ok=True)
            holder = su.tempfile.mkdtemp(prefix=f".{name}.yb-setup-", dir=parent)
        except OSError:
            if not su.os.path.isdir(inst): raise
            holder = su.tempfile.mkdtemp(prefix=".yb-setup-", dir=inst)
        try:
            stage, backup = su.os.path.join(holder, name), su.os.path.join(holder, "backup")
            su.os.mkdir(stage, 0o700); su.os.mkdir(backup, 0o700)
        except BaseException:
            su.shutil.rmtree(holder, ignore_errors=True)
            raise
        self.stage = stage
        return holder

    def copy_into(self, src, dst, holder, top=False):
        """把现有实例拷一份进暂存目录，scaffold 在这份上生成：普通文件连权限和时间一起拷。
        软链只剩两种（link_check 开工前把别的都拒光了）：顶层的 current 和指向 current/… 的代码、钩子不抄，scaffold 在暂存里重建；
        releases/ 里 scaffold 建的钩子链接照原样链过去、不跟着走（老 release 原样留着，换入时比得出“一样”、不换）。"""
        if not su.os.path.isdir(src): return
        su.os.makedirs(dst, exist_ok=True)
        for name in sorted(su.os.listdir(src)):
            s, d = su.os.path.join(src, name), su.os.path.join(dst, name)
            if s == holder or (top and (name in self.STAGE_SKIP or name == "state")): continue
            if top and self.scaffold_link(name, s): continue
            if su.os.path.islink(s): su.shutil.copy2(s, d, follow_symlinks=False)
            elif su.os.path.isdir(s): self.copy_into(s, d, holder)
            elif su.os.path.isfile(s): su.shutil.copy2(s, d)
        if top and su.os.path.isdir(su.os.path.join(src, "state")):
            for name in self.STAGE_STATE:
                s = su.os.path.join(src, "state", name)
                if su.os.path.isfile(s):
                    su.os.makedirs(su.os.path.join(dst, "state"), exist_ok=True)
                    su.shutil.copy2(s, su.os.path.join(dst, "state", name))

    @staticmethod
    def assert_no_links(stage):
        """暂存里除了 releases/（scaffold 自己建的钩子链接，照原样链过来的）不许有任何软链：link_check 开工前把别的都拒光了，这里再核一遍
        （预检和抄之间有人放进一条也过不了）。有就是内部错误，关掉（实例还没动）。scaffold 跑完之后暂存里的是它自己建的，不再查。"""
        for d, dirs, files in su.os.walk(stage, followlinks=False):
            if d == stage: dirs[:] = [x for x in dirs if x != "releases"]
            for name in dirs + files:
                p = su.os.path.join(d, name)
                if su.os.path.islink(p): raise RuntimeError(f"symlink in the stage: {p}")

    def staged_path(self, final, inst):
        """一个最终路径在暂存目录里的对应物。实例目录里的按相对位置放，换入时按目录树逐个对；
        实例外的（自定义的凭据路径）放进临时目录的 outside/，先拷一份现值，换入时单独点名。"""
        final = su.os.path.abspath(final)
        if su.os.path.commonpath([final, inst]) == inst:
            staged = su.os.path.join(self.stage, su.os.path.relpath(final, inst))
        else:
            outside = su.os.path.join(su.os.path.dirname(self.stage), "outside")
            su.os.makedirs(outside, exist_ok=True)
            staged = su.os.path.join(outside, f"{len(self.outside):03d}")
            self.outside.append((staged, final))
        su.os.makedirs(su.os.path.dirname(staged), exist_ok=True)   # 新实例的 state/ 是 scaffold 不建的
        # 暂存里还没有的，先把实例里的现值拷过来：没改动的文件就不写，换进实例时也就不换，实例里的那份连 inode 都不变。
        if not su.os.path.lexists(staged) and not su.os.path.islink(final) and su.os.path.isfile(final): su.shutil.copy2(final, staged)
        return staged

    def reroot(self, stage, inst):
        """scaffold 是对着暂存目录跑的，生成文件里写进去的是暂存目录的路径（服务文件、钩子命令、守则）：换成实例目录的。只动暂存里的普通文件。"""
        old, new = stage.encode(), inst.encode()
        for d, dirs, files in su.os.walk(stage, followlinks=False):
            dirs[:] = [x for x in dirs if not su.os.path.islink(su.os.path.join(d, x))]
            for name in files:
                p = su.os.path.join(d, name)
                if su.os.path.islink(p) or not su.os.path.isfile(p): continue
                try:
                    with open(p, "rb") as f: data = f.read()
                    if old not in data: continue
                    text = data.replace(old, new).decode("utf-8")
                except (OSError, UnicodeDecodeError): continue
                self.confirm_parents(su.os.path.dirname(stage), p)   # 写之前把这个文件要经过的每一级上级从暂存的持有目录逐级打开确认，不经过软链
                su.fsio.write(p, text, mode=su.os.stat(p).st_mode & 0o7777)

    @staticmethod
    def same_entry(a, b):
        """两份是不是同一个东西：内容一样的普通文件，或者指向一样的软链。"""
        return su.journal.same(a, b)

    def commit_stage(self, holder, inst):
        """把暂存目录里和实例不一样的条目逐个换进实例（rename）。先定好要换哪些，在实例里写下换入日志，再动手：
        被覆盖的先备份（普通文件和软链打硬链接，不复制；目录拷一份），写下换入日志，换一条记一笔，全部换完删日志。
        中途失败、进程被杀，都按这本日志倒着还原（rollback_journal）：回滚只用 rename 把备份换回去，磁盘满的时候也还原得回去。
        current 排到最后才切，而且是原子的一下：新的 release 目录整个落地了才轮到它，任何时候被杀，current 指着的都是
        一个完整的 release（服务单元起 bridge 之前还会调 scripts/recover_install.py 按日志回滚）。
        记录是回滚的唯一依据：没记的绝不删，备份找不到了的那一条也不删。
        实例里原来有、暂存里没有的（比如 scaffold 清掉的旧 release）不删。没还原回去的说明马上打出来，记进 self.rollback_left：
        换入抛错往外走的时候它也带得出去，收尾和中止时据此说清还留下了什么。"""
        stage, backup = self.stage, su.os.path.join(holder, "backup")
        entries = []          # {"staged", "final", "bak", "kind", "whole", "sha"}：kind 是 file/link/dir 或 None（原来没有），newdir 是这次新建的上级目录；sha 是原来那份的内容指纹
        is_dir = su.journal.is_tree

        def add(staged, final, whole=False):
            missing, p = [], su.os.path.dirname(final)
            while p and not su.os.path.isdir(p): missing.append(p); p = su.os.path.dirname(p)
            for d in reversed(missing): entries.append({"final": d, "bak": None, "kind": "newdir"})
            had = su.os.path.lexists(final)
            kind = ("dir" if is_dir(final) else "link" if su.os.path.islink(final) else "file") if had else None
            entries.append({"staged": staged, "final": final, "kind": kind, "whole": whole, "bak": None, "sha": None})
            if had: entries[-1].update(bak=su.os.path.join(backup, f"{len(entries) - 1:04d}-{su.os.path.basename(final)}"), sha=su.journal.digest(final))

        # 换入的每一条都是实例里的路径：普通文件按内容比，scaffold 自己的软链（current、指向 current/… 的）按软链比、按软链换；rename 都在同一个文件系统里
        def plan(staged, final):
            if su.os.path.islink(staged) or su.os.path.isfile(staged):
                if not self.same_entry(staged, final): add(staged, final)
            elif is_dir(final):
                for name in sorted(su.os.listdir(staged)): plan(su.os.path.join(staged, name), su.os.path.join(final, name))
            else: add(staged, final, whole=True)

        def back_up(e):
            """备份都在写日志之前做好：日志里有的条目，备份一定已经在了。普通文件和软链打硬链接，目录拷一份，都不占换入那一刻的磁盘。"""
            final, bak = e["final"], e["bak"]
            if bak is None: return
            if e["kind"] == "dir": su.shutil.copytree(final, bak, symlinks=True)
            else:
                try: su.os.link(final, bak, follow_symlinks=False)
                except OSError: su.shutil.copy2(final, bak, follow_symlinks=False)   # 这个文件系统不给打硬链接

        def swap(e):
            """换一条。原来是目录的（或整目录换进来时原位置是文件）先挪掉，其余 rename 一步换掉，中间没有缺口。
            current 不一样：软链先建在临时名上，再 rename 过去（ln -s 到临时名再 rename）；临时名动手前就记进日志。"""
            final = e["final"]
            self.confirm_parents(inst, final)   # 动手前把 final 的每一级上级再逐级确认一遍：哪一级成了软链就拒（wfpath.WriteRefused），不经过软链换入
            if e["kind"] == "newdir": su.os.mkdir(final); return
            if e["kind"] == "dir" or (e["whole"] and su.os.path.lexists(final) and not is_dir(final)): su.journal.drop(final)
            if final == cur:
                e["tmp"] = tmp = su.os.path.join(inst, f".current.{su.os.getpid()}.lnk")
                if su.os.path.lexists(tmp): su.os.unlink(tmp)
                record()
                su.os.symlink(su.os.readlink(e["staged"]), tmp)
                su.os.rename(tmp, final)
                return
            su.os.rename(e["staged"], final)

        jpath, cur = su.journal.path(inst), su.os.path.join(inst, "current")
        def record():
            su.fsio.write_json(jpath, {"inst": inst, "backup": backup, "entries": [{k: v for k, v in e.items() if k != "staged"} for e in entries]})

        for staged, final in self.outside: plan(staged, final)
        plan(stage, inst)
        # current 排到最后：它前面的都落地了（新的 release 目录是完整的）才切它。任何时候被杀，current 指着的都是一个完整的 release
        entries.sort(key=lambda e: e["final"] == cur)
        # 换入这一下不许被打断：Ctrl-C、挂断先挡住，换完（或还原完）再放出来。不在主线程里挡不住就不挡。
        mask = None
        try:
            sigs = [getattr(su.signal, s) for s in ("SIGINT", "SIGHUP") if hasattr(su.signal, s)]
            if sigs: mask = (su.signal.pthread_sigmask(su.signal.SIG_BLOCK, sigs), sigs)
        except (ValueError, OSError): mask = None
        done = False
        try:
            for e in entries: back_up(e)
            record()
            for e in entries:
                swap(e)
                e["done"] = True
                record()
            su.os.unlink(jpath)
            done = True
        except BaseException:
            self.rollback_journal(inst)
            raise
        finally:
            if mask:
                try: su.signal.pthread_sigmask(su.signal.SIG_SETMASK, mask[0])
                except KeyboardInterrupt:
                    if not done: raise        # 换入成功那一刻按下的 Ctrl-C：实例已经完整，不算中断

    def rollback_journal(self, inst):
        """按实例里的换入日志倒着还原，只用 rename，每还原一条记一笔（回滚自己被打断，下次靠它和 sha 接着还原）。
        没还原的条目备份还在的，日志留着，下次运行开头接着还原；备份都没了的只留下上面的说明（说清备份在哪），日志删掉。
        日志不合格的（有 broken）一个文件都不动：交给下次开头的 recover_journal 报给主人。"""
        j = su.journal.read(inst)
        if not j or j.get("broken"): return
        why_text = lambda why: self.T("setup.rollback_backup_missing") if why == "backup_missing" else why
        left = su.journal.rollback(j["entries"], lambda e, why: self.note_rollback(self.T("setup.rollback_failed", path=e["final"], why=why_text(why))),
                                su.journal.marker(inst, j, self.note_rollback, self.T))
        if not left or not all(e.get("bak") is None or su.os.path.lexists(e["bak"]) for e, _why in left):
            try: su.os.unlink(su.journal.path(inst))
            except OSError as e: self.note_rollback(self.T("setup.rollback_failed", path=su.journal.path(inst), why=su.plain_error(e)))

    def recover_journal(self, inst):
        """实例里有上次被打断的换入留下的日志：先按它回滚，还原不了就不动实例。"""
        found, left = su.journal.recover(inst, self.say, lambda text: self.say(text, error=True), self.T)
        if left: raise su.StepFailure(self.T("setup.journal_unrecovered"), self.T("setup.journal_unrecovered_how"))

    def lock_instance(self, inst):
        """向导和 scaffold 锁的是同一个东西：实例目录本身（不锁暂存副本），从进实例拿到收尾。
        拿不到就是另一个安装/升级正在跑。新实例的目录这里先建出来（空的）才有得锁，没做成时撤掉。"""
        self.inst_dir, self.inst_made = inst, not su.os.path.lexists(inst)
        try: su.os.makedirs(inst, exist_ok=True)
        except OSError as e:
            raise su.StepFailure(self.T("setup.stage_failed", path=su.os.path.dirname(inst), why=su.plain_error(e)), self.T("setup.mkdir_failed_how")) from e
        try:
            self.inst_lock = su.os.open(inst, su.os.O_RDONLY)
            su.fcntl.flock(self.inst_lock, su.fcntl.LOCK_EX | su.fcntl.LOCK_NB)
        except BlockingIOError:
            self.close_lock()
            raise su.StepFailure(self.T("setup.lock_busy", instance=inst), self.T("setup.lock_busy_how")) from None
        except OSError: pass   # 这种文件系统不支持锁

    def close_lock(self):
        if getattr(self, "inst_lock", None) is not None:
            try: su.os.close(self.inst_lock)
            except OSError: pass
            self.inst_lock = None
        made, inst = getattr(self, "inst_made", False), getattr(self, "inst_dir", "")
        self.inst_made = False
        if made and su.os.path.isdir(inst) and not su.os.listdir(inst):
            try: su.os.rmdir(inst)     # 这次为了加锁才建的空目录：没做成就不留下
            except OSError: pass

    def clean_residue(self, inst):
        """上次被打断的运行留下的暂存目录（实例旁边的 .<名字>.yb-setup-* 和实例里面的 .yb-setup-*）清掉。
        排在按日志回滚之后：备份在暂存目录里，回滚完它才没用。别的实例的暂存目录不动。
        日志自己的临时文件（.yb-setup-journal.json.<hex>.tmp，名字也以 .yb-setup- 开头）是写了一半的旧进度、不是目录：
        开头的 recover() 已经清过，这里跳过它，不拿它当目录删（会报 NotADirectoryError）。"""
        name = su.os.path.basename(inst.rstrip(su.os.sep)) or "inst"
        for d, prefix in ((su.os.path.dirname(inst), f".{name}.yb-setup-"), (inst, ".yb-setup-")):
            try: names = su.os.listdir(d)
            except OSError: continue
            for n in names:
                if not n.startswith(prefix) or su.journal.own_tmp().fullmatch(n): continue
                p = su.os.path.join(d, n)
                try: su.shutil.rmtree(p) if su.os.path.isdir(p) and not su.os.path.islink(p) else su.os.unlink(p)
                except OSError as e: self.say(self.T("setup.rollback_failed", path=p, why=su.plain_error(e)), error=True)
                else: self.say(self.T("setup.residue_cleaned", path=p))

    def note_rollback(self, why):
        """一条没还原回去的说明：马上打出来，也记着；收尾和中止时据此说清还留下了什么。"""
        self.rollback_left.append(why)
        self.say(why, error=True)

    def after_failed_generate(self, holder, workdir, workdir_preexisted):
        """生成没成：实例没动过。撤掉暂存目录和这次新建的工作目录；
        有没还原回去的（换入中途失败又没写回）才留下暂存目录里的备份，好让人找回。"""
        if not workdir_preexisted:
            try: su.os.rmdir(workdir)
            except OSError: pass
        if not holder: return
        if self.rollback_left:
            self.say(self.T("setup.rollback_backup_kept", path=su.os.path.join(holder, "backup")), error=True)
            return
        try: su.shutil.rmtree(holder)
        except OSError as e: self.say(self.T("setup.rollback_failed", path=holder, why=su.plain_error(e)), error=True)

    def confirm_parents(self, root, final):
        """动手（换入的 rename、mkdir，往暂存里写）之前，把 final 的每一级上级目录再逐级确认一遍（wfpath.open_rel：从 root 一级一级 O_NOFOLLOW 打开）：
        预检之后哪一级被换成软链就拒（wfpath.WriteRefused），rename、mkdir、写文件不经过软链。root 是实例、实例锁又在手上时从锁句柄打开，
        别的 root（暂存的持有目录）只打开它自己；root 之外的路径从 / 逐级打开。"""
        final, base = su.os.path.abspath(final), su.os.path.abspath(root)
        rel = su.os.path.relpath(su.os.path.dirname(final), base)
        if ".." not in rel.split(su.os.sep) and base == self.inst_dir and self.inst_lock is not None: rfd, mine = self.inst_lock, False
        else: rfd, mine = (su.wfpath.root_fd_of(base) if ".." not in rel.split(su.os.sep) else su.wfpath.open_dir_fd(su.os.sep)), True   # 别的根：只打开它自己
        try:
            if ".." in rel.split(su.os.sep): pfd = su.wfpath.open_dir_fd(su.os.path.dirname(final))   # root 之外的路径：从 / 逐级打开
            else: pfd = su.wfpath.open_rel(rfd, rel)[0]
            su.os.close(pfd)
        finally:
            if mine: su.os.close(rfd)

    def write_why(self, e, inst=""):
        """写入层（wfpath 的逐级助手）为什么拒，按类翻译成给主人看的一句：卡在哪一级（相对实例根的拼回完整路径）、它指向哪里。"""
        if not isinstance(e, su.wfpath.WriteRefused): return su.plain_error(e)
        where = e.where if su.os.path.isabs(e.where) or not inst else su.os.path.join(inst, e.where)
        return self.T("setup.write_kind." + e.kind, where=where, target=e.detail, nlink=e.detail)

    def write_credentials_if_changed(self, path, obj):
        """凭据只在内容变了或文件不存在时写；一创建就是 0600。没变时不重写文件。
        写和改权限都走 wfpath 的逐级助手：从实例根一级一级打开，任何一级上级目录是软链就拒（不往实例外写）；现有文件有硬链接也拒
        （fchmod 会连实例外同一个 inode 的那份一起改）。拒绝抛 wfpath.WriteRefused，盘上不变。"""
        old, root = self.read_json(path), (self.inst_dir or su.os.path.dirname(path))
        if old == obj and su.os.path.lexists(path):
            try:
                if su.os.stat(path, follow_symlinks=False).st_mode & 0o077: su.wfpath.fchmod_under(root, path, 0o600)
            except OSError: pass   # 这种文件系统不支持改权限：和以前一样只提醒不了
            return
        su.wfpath.write_atomic_under(root, path, su.json.dumps(obj, ensure_ascii=False), mode=0o600)

    def run_scaffold(self, inst, env=None):
        """生成只能由 scripts/scaffold.py 做。Ctrl-C 时子进程也收尾，不把它留成孤儿。"""
        argv = [su.sys.executable, su.os.path.join(su.ROOT, "scripts", "scaffold.py"), inst]
        p = su.subprocess.Popen(argv, stdout=su.subprocess.PIPE, stderr=su.subprocess.PIPE, text=True,
                             env=dict(env or self.env), stdin=su.subprocess.DEVNULL)
        try:
            out, err = p.communicate(timeout=600)
            return p.returncode, out or "", err or ""
        except KeyboardInterrupt:
            try: p.terminate()
            except OSError: pass
            try: p.communicate(timeout=5)
            except su.subprocess.TimeoutExpired:
                try: p.kill()
                except OSError: pass
                p.wait()
            raise
        except su.subprocess.TimeoutExpired:
            try: p.kill()
            except OSError: pass
            out, err = p.communicate()
            return 124, out or "", (err or "") + " timeout"

    def scaffold_move_messages(self, report, stage, inst):
        """scaffold 在暂存目录里挪开的主人目录，换成实例里的最终路径后给向导输出。报告坏了不猜：没有挪开报告就没有这些行。"""
        def final(path):
            try:
                if su.os.path.commonpath([path, stage]) == stage:
                    return su.os.path.join(inst, su.os.path.relpath(path, stage))
            except (OSError, ValueError): pass
            return path
        rows = []
        try:
            with open(report, encoding="utf-8") as f: lines = f.readlines()
        except FileNotFoundError: return []
        for line in lines:
            try: row = su.json.loads(line)
            except ValueError: continue
            path, backup = str(row.get("path") or ""), str(row.get("backup") or "")
            if path and backup:
                rows.append(self.T("setup.scaffold_moved_aside", path=final(path), backup=final(backup)))
        return rows

    def current_release(self, inst):
        """current 现在指着的 release 名（scaffold 建成的链接 releases/<序号>-<提交>）；不是这种链接就是空串。"""
        try: target = su.os.readlink(su.os.path.join(inst, "current"))
        except OSError: return ""
        m = self.SCAFFOLD_CURRENT.fullmatch(target)
        return su.os.path.basename(target) if m else ""

    def clean_releases(self, inst, prev=""):
        """装完后清旧 release：换入只添不删（实例里有、暂存里没有的条目不删），每次生成都建新 release，不清就一直堆。
        scaffold 建成的里只留最近 KEEP_RELEASES 个；current 指着的和回滚要用的那个（这次换入前 current 指的 prev）永远不删。
        只认 scaffold 起的名字，删只经 fsio.rmdir_under（严格在实例的 releases/ 之下，不经过软链）；别的条目、releases/ 自己不是普通目录，都不碰。
        清不掉不影响安装结果，只在输出里说一句。"""
        rel_dir = su.os.path.join(inst, "releases")
        try:
            if su.os.path.islink(rel_dir) or not su.os.path.isdir(rel_dir): return
            keep = {x for x in (self.current_release(inst), prev) if x}
            rows = sorted((int(n.split("-")[0]), n) for n in su.os.listdir(rel_dir)
                          if self.RELEASE_RE.fullmatch(n) and not su.os.path.islink(su.os.path.join(rel_dir, n)) and su.os.path.isdir(su.os.path.join(rel_dir, n)))
            keep |= {n for _, n in rows[-self.KEEP_RELEASES:]}
            left = [su.os.path.join(rel_dir, n) for _, n in rows if n not in keep and not su.fsio.rmdir_under(su.os.path.join(rel_dir, n), rel_dir, "old release")]
        except (OSError, ValueError): left = [rel_dir]   # 列目录这一步就没成：说清是哪一处没清
        if left: self.say(self.T("setup.release_cleanup_failed", lines="\n".join(left)), error=True)

    def step_generate(self):
        imd = self.data.get("im") or {}
        channel = imd.get("channel")
        inst = self.ask_instance()
        self.validate_instance_dir(inst)
        self.lock_instance(inst)
        self.recover_journal(inst)      # 上次被打断的换入：先按日志回滚到换入前，再谈别的
        self.clean_residue(inst)
        existing = self.read_existing_config(inst)
        # 凭据路径预检和写入用同一个字面（下面 vals 里放的、最后写凭据的都是它），不各自化简：带 . 或 .. 的在 link_check 里开工前就拒
        credential = self.credential_path(inst, channel, existing)
        # 开工前（下面要建工作目录和暂存）：实例里有 scaffold 没建的软链接就拒，实例一个字节不动
        self.link_check(inst, [credential])
        prev_release = self.current_release(inst)   # 这次换入前 current 指的 release：装完清旧时留着回滚用
        validation = imd.get("validation") or {}
        hints = imd.get("hints") or {}
        try:
            bot_name = existing.get("name") or validation.get("bot_name") or ("Assistant" if self.lang == "en" else "小助理")
            owner_name = existing.get("owner_name") or hints.get("owner_name") or self.env.get("USER") or ("Owner" if self.lang == "en" else "主人")
            vals = {
                "name": self.ask("name", "generate", "setup.name_prompt", default=bot_name),
                "owner_name": self.ask("owner_name", "generate", "setup.owner_name_prompt", default=owner_name),
                "workdir": su.os.path.abspath(self.expand(self.ask("workdir", "generate", "setup.workdir_prompt", default=self.default_workdir(inst, existing)))),
            }
            if su.os.path.lexists(vals["workdir"]) and not su.os.path.isdir(vals["workdir"]):
                raise su.StepFailure(self.T("setup.workdir_not_dir", path=vals["workdir"]), self.T("setup.workdir_not_dir_how"))
            if su.os.path.realpath(vals["workdir"]) == su.os.path.realpath(inst):
                raise su.StepFailure(self.T("setup.workdir_is_instance", path=vals["workdir"]), self.T("setup.workdir_is_instance_how"))
            if channel == "feishu":
                owner_default = existing.get("owner_open_id") or hints.get("owner_open_id") or ""
                vals["owner_open_id"] = self.ask("owner_open_id", "generate", "setup.owner_open_id_prompt", default=owner_default)
                vals["bot_open_id"] = self.ask("bot_open_id", "generate", "setup.bot_open_id_prompt", default=existing.get("bot_open_id") or validation.get("bot_open_id") or "")
                vals["feishu_credentials_file"] = credential
            else:
                vals["owner_userid"] = self.ask("owner_userid", "generate", "setup.owner_userid_prompt", default=existing.get("channels", {}).get("wecom", {}).get("owner_userid") or "")
                vals["credentials_file"] = credential
        except BaseException:
            raise

        workdir_preexisted = su.os.path.isdir(vals["workdir"])
        holder, committed = "", False
        try:
            try:
                su.os.makedirs(vals["workdir"], exist_ok=True)
            except OSError as e:
                raise su.StepFailure(self.T("setup.mkdir_failed", path=getattr(e, "filename", "") or vals["workdir"], why=su.plain_error(e)), self.T("setup.mkdir_failed_how")) from e
            self.stage, self.outside = "", []
            try:
                holder = self.open_stage(inst)
            except OSError as e:
                raise su.StepFailure(self.T("setup.stage_failed", path=su.os.path.dirname(inst), why=su.plain_error(e)), self.T("setup.mkdir_failed_how")) from e
            # 到这里为止实例还没动过。接下来所有要写的文件都落在暂存目录里。
            self.copy_into(inst, self.stage, holder, top=True)
            self.assert_no_links(self.stage)
            cfg = self.make_config(inst, vals)
            updates = su.json_diff(existing, cfg) if existing else (cfg if cfg else su.MISSING)
            if updates is not su.MISSING and updates:
                su.fsio.patch_json(su.os.path.join(self.stage, "config.json"), updates)
            self.say(self.T("setup.generating"))
            scaffold_env = dict(self.env)
            move_report = su.os.path.join(holder, "scaffold-moves.jsonl")
            scaffold_env["YB_SCAFFOLD_REPORT"] = move_report
            if self.scaffold_runner:
                got = self.scaffold_runner(self.stage, scaffold_env)
                if isinstance(got, su.subprocess.CompletedProcess): rc, out, err = got.returncode, got.stdout, got.stderr
                elif isinstance(got, (tuple, list)): rc, out, err = (list(got) + [0, "", ""])[:3]
                else: rc, out, err = int(bool(got) is False), "", ""
            else:
                rc, out, err = self.run_scaffold(self.stage, scaffold_env)
            if rc:
                why = su.redact((err or out or "").strip()[-1000:], self.secrets)
                raise su.StepFailure(self.T("setup.scaffold_failed", why=why), self.T("setup.scaffold_failed_how"))
            move_messages = self.scaffold_move_messages(move_report, self.stage, inst)
            self.reroot(self.stage, inst)
            runtime_file = su.os.path.join(inst, "state", "runtime.json")
            runtime = self.read_json(runtime_file)
            ctrl = {"agent": self.data["controller"]["agent"]}
            if self.data["controller"].get("model"): ctrl["model"] = self.data["controller"]["model"]
            if runtime.get("ctrl") != ctrl:
                runtime["ctrl"] = ctrl
                su.fsio.write_json(self.staged_path(runtime_file, inst), runtime, indent=1)
            cat_file = su.os.path.join(inst, "state", "agents-models.json")
            cat = self.read_json(su.os.path.join(self.tmp.name, "agents-models.json"))
            agent_name = self.data["controller"]["agent"]
            ctrl_model = self.data["controller"].get("model") or ""
            cat["default_agent"] = agent_name
            if ctrl_model:
                cat.setdefault("defaults", {})[agent_name] = {"model": ctrl_model, "effort": "", "ts": su.time.time()}
            old_cat = self.read_json(cat_file)
            if ctrl_model:
                old_default = ((old_cat.get("defaults") or {}).get(agent_name) or {})
                if (isinstance(old_default, dict) and old_default.get("model") == ctrl_model
                        and str(old_default.get("effort") or "") == ""):
                    cat.setdefault("defaults", {})[agent_name] = su.copy.deepcopy(old_default)
            merged = su.copy.deepcopy(old_cat)
            merged.setdefault("agents", {}).update(cat.get("agents") or {})
            merged.setdefault("defaults", {}).update(cat.get("defaults") or {})
            merged["default_agent"] = agent_name
            if merged != old_cat: su.fsio.write_json(self.staged_path(cat_file, inst), merged, indent=1)
            # 全部生成成功，才开始换进实例。
            try:
                self.commit_stage(holder, inst)
            except (OSError, ValueError) as e:
                raise su.StepFailure(self.T("setup.commit_failed", path=getattr(e, "filename", "") or inst, why=self.write_why(e, inst) if isinstance(e, ValueError) else su.plain_error(e)), self.T("setup.commit_failed_how")) from e
            committed = True
            # 凭据不进暂存目录（暂存里不留明文）：换入完成后直接写进实例，一创建就是 0600。
            # 飞书的应用配置（实例自己的 lark-cli 目录，带着密钥）也在换入之后才写；写不成按生成失败报，实例其余部分已经换好
            credential_path = vals.get("feishu_credentials_file") if channel == "feishu" else vals.get("credentials_file")
            creds = imd.get("credentials") or {}
            obj = ({"app_id": creds.get("app_id"), "app_secret": getattr(self, "_feishu_secret", "")} if channel == "feishu"
                   else {"bot_id": creds.get("bot_id"), "secret": getattr(self, "_wecom_secret", "")})
            try: self.write_credentials_if_changed(credential_path, obj)
            except ValueError as e:   # 写入层拒了（预检之后有人换了软链或硬链接进来）：实例外的文件没动
                raise su.StepFailure(self.T("setup.credentials_refused", path=credential_path, why=self.write_why(e, inst)), self.T("setup.credentials_failed_how")) from e
            except OSError as e:
                raise su.StepFailure(self.T("setup.credentials_failed", path=credential_path, why=su.plain_error(e)),
                                  self.T("setup.credentials_failed_how")) from e
            if channel == "feishu": self.note_lark_login(inst, self.configure_feishu(getattr(self, "_feishu_creds", {}) or {}, inst))
        except KeyboardInterrupt:
            if not committed:
                self.after_failed_generate(holder, vals["workdir"], workdir_preexisted)
                raise
        except su.StepFailure:
            self.after_failed_generate(holder, vals["workdir"], workdir_preexisted)
            raise
        except Exception as e:
            self.after_failed_generate(holder, vals["workdir"], workdir_preexisted)
            raise su.StepFailure(self.T("setup.generate_error", why=su.plain_error(e)), self.T("setup.generate_error_how")) from e
        for message in move_messages: self.say(message)
        self.say(self.T("setup.generated", instance=inst))
        self.clean_releases(inst, prev_release)
        if self.service_running(inst): self.say(self.T("setup.generated_restart"))
        if holder:
            try: su.shutil.rmtree(holder)
            except OSError as e: self.say(self.T("setup.rollback_failed", path=holder, why=su.plain_error(e)), error=True)
        self.data["instance_dir"] = inst
        self.data["config"] = {"path": su.os.path.join(inst, "config.json"), "workdir": vals["workdir"], "name": vals["name"], "owner_name": vals["owner_name"]}
        self.data["steps"]["generate"] = "done"

__all__ = ['WizardApplyMixin']
