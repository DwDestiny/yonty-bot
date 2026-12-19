"""前置检查与体检：命令执行/路径检查、实例目录校验、软链预检、脚手架链接清单和安装后体检。

Input:  scripts/setup.py 注入的 su（门面上的全局名字：sysreq、upgrade、fsio、ROOT 等），用到时现取
Output: scaffold_links 与 WizardChecksMixin（检查、软链预检和体检方法）；setup.py 按 __all__ 绑回
Pos:    scripts/setup.py 拆出来的检查/体检部件；只放代码不放状态，全局名字都写成 su.X，测试 patch 门面即穿透
"""

def scaffold_links():
    """scaffold 会在实例顶层建成的软链的名字，读 scripts/scaffold_manifest.py 这一份共享清单，不靠语法树猜 scaffold 的写法。
    清单取不到就抛错（宁可不跑，也不按一份猜的清单放行软链）。"""
    if su._SCAFFOLD_LINKS is None:
        path = su.os.path.join(su.ROOT, "scripts", "scaffold_manifest.py")
        spec = su.importlib.util.spec_from_file_location("yb_setup_scaffold_manifest", path)
        mod = su.importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        su._SCAFFOLD_LINKS = tuple(mod.INSTANCE_LINKS)
    return su._SCAFFOLD_LINKS

class WizardChecksMixin:
    """checks 部件的方法；全局名字经 su 现取 scripts/setup.py 门面。"""

    def run_cmd(self, argv, input_text=None, timeout=30, cwd=None, pass_fds=(), env=None):
        env = dict(self.env, **(env or {}))   # env 是在这一份上多给的变量（起 lark-cli 时带实例自己的配置目录）
        if self.command_runner: return self.command_runner(argv, input_text=input_text, timeout=timeout, env=env, cwd=cwd)
        try:
            kw = {"capture_output": True, "text": True, "timeout": timeout, "env": env, "cwd": cwd, "pass_fds": tuple(pass_fds)}
            if input_text is not None:
                return su.subprocess.run(argv, input=input_text, **kw)
            return su.subprocess.run(argv, stdin=su.subprocess.DEVNULL, **kw)
        except OSError as e:
            return su.subprocess.CompletedProcess(argv, 127, "", su.plain_error(e))
        except su.subprocess.TimeoutExpired as e:
            return su.subprocess.CompletedProcess(argv, 124, e.stdout or "", (e.stderr or "") + " timeout")

    def which(self, cmd):
        if callable(self.dep_which): return self.dep_which(cmd)
        if isinstance(self.dep_which, dict): return self.dep_which.get(cmd)
        return su.shutil.which(cmd, path=self.env.get("PATH"))

    def no_exec_on_path(self, name):
        """PATH 的绝对项里有这个名字的文件、只是没有执行权限：返回它的路径，没有返回空串。_exe 只认有执行位的，这样的一道“没装”，
        可文件明明在：向导要说“<程序> 起不来：没有执行权限”。只查文件在不在，不起它。"""
        if not name or su.os.sep in name: return ""
        for d in (self.env.get("PATH") or "").split(su.os.pathsep):
            if d and su.os.path.isabs(d):
                p = su.os.path.join(d, name)
                if su.os.path.isfile(p) and not su.os.access(p, su.os.X_OK): return p
        return ""

    def expand(self, path):
        """按注入的 HOME 展开 ~，测试不碰真 home；运行时 self.env 就是 os.environ。"""
        p = str(path or "")
        home = str(self.env.get("HOME") or su.os.path.expanduser("~"))
        if p == "~": return home
        if p.startswith("~/"): return su.os.path.join(home, p[2:])
        return su.os.path.expanduser(p)

    def probable_instance_dir(self):
        raw = self.answers.peek("instance_dir", "generate")
        if raw: return su.os.path.abspath(self.expand(str(raw)))
        return su.os.path.abspath(su.os.path.join(su.os.path.expanduser(self.env.get("HOME", "~")), "work", "mybot"))

    def validate_instance_dir(self, inst):
        real_inst = su.os.path.realpath(inst)
        real_root = su.os.path.realpath(su.ROOT)
        if real_inst == real_root or real_inst.startswith(real_root.rstrip(su.os.sep) + su.os.sep):
            raise su.StepFailure(self.T("setup.instance_in_checkout", instance=inst), self.T("setup.instance_in_checkout_how"))
        if su.os.path.lexists(inst) and not su.os.path.isdir(inst):
            raise su.StepFailure(self.T("setup.instance_not_dir", instance=inst), self.T("setup.instance_not_dir_how"))

    def read_existing_config(self, inst):
        try:
            # 不带阻塞地打开：config.json 指到管道、设备上时读不到就当没有（普通 open 会一直等写入的一方，向导卡死在这里）
            fd = su.os.open(su.os.path.join(inst, "config.json"), su.os.O_RDONLY | su.os.O_NONBLOCK | su.os.O_CLOEXEC)
            with su.os.fdopen(fd, encoding="utf-8") as f: d = su.json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def read_json(path):
        try:
            with open(path, encoding="utf-8") as f: d = su.json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def service_running(inst):
        """服务心跳 5 分钟内还在写，按正在跑提示重启；读不了、写坏了都按看不出。"""
        try:
            with open(su.os.path.join(inst, "state", "heartbeat"), encoding="utf-8") as f: at = float(f.read().strip())
        except (OSError, ValueError): return False
        return su.time.time() - at < 300

    def step_health(self):
        inst = self.data.get("instance_dir")
        cfg = self.read_existing_config(inst)
        with open(su.os.path.join(su.APP, "deps.json"), encoding="utf-8") as f: manifest = su.json.load(f)
        miss = su.upgrade.missing_deps(manifest, cfg, lambda c: self.which(c))
        self.data["health"] = {"missing": miss}
        if miss:
            text = su.upgrade.deps_text(miss, self.lang, su.sysreq.os_id())
            self.say(self.T("setup.health_missing", missing=text), error=True)
            self.say(self.T("setup.health_missing_how"), error=True)
        else:
            self.say(self.T("setup.health_ok"))
        note = su.sysreq.warning_sentence(self.lang, su.sysreq.node_warnings(which=lambda c: self.which(c), run=lambda argv: self.run_cmd(argv)))
        if note: self.say(note)
        self.data["steps"]["health"] = "done"

    LINK_SKIP = ("releases", "state", "node_modules", "_tmp", "chat-ws")

    RELEASE_RE = su.re.compile(r"[0-9]{4,}-(?:[0-9a-f]{7,40}|v[0-9A-Za-z.+-]+)")   # scaffold 的 build_release 起的 release 名：<序号>-<提交>（取不到提交就是 v<版本>）

    SCAFFOLD_CURRENT = su.re.compile(r"releases/" + RELEASE_RE.pattern)   # current → releases/<序号>-<提交>

    SCAFFOLD_HALF_DONE = su.re.compile(r"\." + RELEASE_RE.pattern + r"\.[0-9]+")   # 没做完的 release：.<序号>-<提交>.<进程号>，scaffold 自己清

    HOOK_LINKS = {"hooks/git": ("fcb-forward", "fcb-githook"), "hooks/git-owner": ("../git/fcb-forward", "../git/fcb-githook")}   # 和 scripts/scaffold.py 的 build_release 同一份形状

    def scaffold_link(self, name, p):
        """实例顶层的这一条软链是 scaffold 自己建的、而且正是它会建成的样子：current → releases/<序号>-<提交>，代码和钩子 → current/<同名>（scaffold_links()）。
        只有这种放行；copy_into 也不抄它，scaffold 在暂存里重建。"""
        if not su.os.path.islink(p): return False
        target = su.os.readlink(p)
        return target == su.os.path.join("current", name) if name in su.scaffold_links() else name == "current" and bool(self.SCAFFOLD_CURRENT.fullmatch(target))

    def link_check(self, inst, extra=()):
        """开工前（动任何文件之前）把实例里的软链接数一遍。向导不处理软链接：只放行 scaffold 自己建的（scaffold_link），别的一律拒——
        config.json、守则、prompts、roles、凭据，指向目录的、指向实例外的、目标不在的，连 scaffold 管的名字指向别处的（代码链到实例外、
        链到 current/ 下别的名字，守则或 config.json 链到 current/ 下）也一样。说清每个文件、它指向哪里、换成普通文件后重跑，实例一个字节没动。
        不进去的只有 LINK_SKIP 这几处（目录自己是软链的照样拒），其余整棵树逐层看；state 只查 STATE_FILES 和 extra 点名的凭据文件
        （向导会抄进暂存或读写的那几个），state/ 其余的条目和 _tmp、node_modules、chat-ws 里面的软链向导不碰，不管。
        releases/ 自己不进去，但里面的条目另核：名字得是 scaffold 起的（RELEASE_RE，没做完的半成品 SCAFFOLD_HALF_DONE）而且是目录，
        别的条目（多出来的文件、目录、.0009-attacker 这种）拒；每个 release 里再按 scaffold 的清单核链接（release_links）。
        extra 点名的文件（凭据）是向导直接写的：它要经过的每一级上级目录都不能是软链——实例里的从实例根往下看，实例外的（自定义的绝对路径）从 / 往下看
        （以前实例外的直接跳过，父目录是软链要到换入之后写凭据时才拒）；现有文件有硬链接也拒（改权限会连实例外那份一起改）。
        写入时 wfpath 的逐级助手再拒一遍，这里是为了开工前就说清、实例一个字节不动。
        extra 点名的凭据路径还得是绝对路径、任何一段都不是 . 或 ..：预检照写的字面逐级看，写入层先化简 ..，带 .. 的两边走的不是同一条路
        （第十四轮复现：missing/../credlink/x.json 预检在 missing 处停扫，漏了化简后的软链父目录，换入之后写凭据才拒，config、current 已经换了）。
        预检和写入用同一个路径字面，不各自化简；带 . 或 .. 的开工前就拒，改的是 config.json 里的那一段。"""
        bad, stray, faulty = [], [], []

        def check(p):
            if su.os.path.islink(p): bad.append(self.T("setup.link_line", path=p, target=su.os.readlink(p)))

        def path_faults(p):
            """凭据路径本身不合要求的各处：不是绝对路径、哪一段是 . 或 ..。一类说一行（.. 和 . 各算一类），照原样点名整条路径。"""
            parts = str(p).split(su.os.sep)
            return ([] if su.os.path.isabs(p) else [self.T("setup.path_relative_line", path=p)]) + [
                self.T("setup.path_dot_line", path=p, part=seg) for seg in ("..", ".") if seg in parts]

        def parent_links(p):
            """p 要经过的上级目录里，哪些是软链：实例里的从实例根往下看，实例外的（自定义到实例外的绝对凭据路径）从 / 往下看。
            不先化简 ..：软链后面的 .. 物理上落到它指向的那个目录的上一级，照化简后的路径看就漏了这级软链，所以照写的顺序逐级看。"""
            p, root = (su.os.path.abspath(p) if not su.os.path.isabs(p) else p), inst.rstrip(su.os.sep) or su.os.sep
            d, out = su.os.path.dirname(p), []
            q = root if d == root or d.startswith(root + su.os.sep) else su.os.sep
            for part in d[len(q):].split(su.os.sep):
                if part in ("", "."): continue
                if part == "..": q = su.os.path.dirname(q); continue
                q = su.os.path.join(q, part)
                if su.os.path.islink(q): out.append(q)
                elif not su.os.path.isdir(q): break
            return out

        def walk(d, top=False):
            for name in sorted(su.os.listdir(d)):
                s = su.os.path.join(d, name)
                if top and self.scaffold_link(name, s): continue
                if su.os.path.islink(s): check(s)
                elif top and name in self.LINK_SKIP: continue
                elif su.os.path.isdir(s): walk(s)
        walk(inst, top=True)
        for name in self.STATE_FILES: check(su.os.path.join(inst, "state", name))
        rel_dir = su.os.path.join(inst, "releases")
        if su.os.path.isdir(rel_dir) and not su.os.path.islink(rel_dir):
            for name in sorted(su.os.listdir(rel_dir)):
                r = su.os.path.join(rel_dir, name)
                if su.os.path.islink(r): check(r)      # release 条目自己是软链
                elif not (self.SCAFFOLD_HALF_DONE.fullmatch(name) or self.RELEASE_RE.fullmatch(name)) or not su.os.path.isdir(r):
                    stray.append(r)   # 不是 scaffold 起的名字，或者名字像 release 却不是目录
                else:
                    for p, t in sorted(self.release_links(r).items()): check(p)
        for p in extra:
            check(p)
            # 带 .. 或 . 的照旧把软链、硬链接也查一遍、逐条点名：改掉那一段之后还剩什么，一次说全。软链后面的 .. 物理上落到它指向的目录的上一级，
            # 这里点的就是那一级（parent_links 照写的顺序看）；写入层化简后走的是另一条路，所以这类路径下面一并拒，不让两边各看各的
            faulty += path_faults(p)
            for q in parent_links(p): bad.append(self.T("setup.link_parents_line", path=q, target=su.os.readlink(q), file=p))
            try: nlink = su.os.stat(p, follow_symlinks=False).st_nlink
            except OSError: nlink = 1
            if nlink > 1: bad.append(self.T("setup.hard_line", path=p, nlink=nlink))
        if bad or stray or faulty:
            why = "\n".join(x for x in (self.T("setup.link_rejected", lines="\n".join(bad)) if bad else "",
                                        self.T("setup.release_rejected", lines="\n".join(self.T("setup.release_line", path=p) for p in stray)) if stray else "",
                                        self.T("setup.path_rejected", lines="\n".join(faulty)) if faulty else "") if x)
            how = "\n".join(x for x in (self.T("setup.link_how") if bad else "", self.T("setup.release_how") if stray else "",
                                        self.T("setup.path_how") if faulty else "") if x)
            raise su.StepFailure(why, how)

    def release_links(self, release):
        """一个 release 里不是 scaffold 建成样子的软链：路径 → 指向。scaffold 只在 hooks/git、hooks/git-owner 里建链接，指向本 release 里的
        fcb-forward（pre-push 是 fcb-githook）；别处出现的、指向别的（改指实例外、指到别的 release、bridge.py 被换成链接）都算。"""
        bad = {}
        for d, dirs, files in su.os.walk(release, followlinks=False):
            for name in dirs + files:
                p = su.os.path.join(d, name)
                if su.os.path.islink(p) and su.os.readlink(p) not in self.HOOK_LINKS.get(su.os.path.relpath(su.os.path.dirname(p), release), ()):
                    bad[p] = su.os.readlink(p)
        return bad

__all__ = ['scaffold_links', 'WizardChecksMixin']
