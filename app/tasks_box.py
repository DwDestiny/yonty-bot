"""沙箱：定时运行、它的验证命令和探针共用的 bwrap 沙箱，私密路径和凭据怎么盖。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
        删目录只经 fsio 的安全入口：建工作树失败时建了一半的目录（可能已经是仓库根）走 rmdir_tree_under，只删 TASK_ROOT 的下一级
        沙箱开不开（P1b MR3）：看范围种类，不只看有没有范围文件。别家的智能体本来就在沙箱里跑（带着默认范围、沙箱范围照样搭）；
        Claude 下只有带权限范围的任务（定时、成员的已批范围、任务自带范围）才套 bwrap，默认成员的默认范围跟没有范围时一样不套
        附件（attach_private、attach_stage）：任务记的附件每段开工拷进工作树的 _tmp/<附件目录>/。拷而不挂进沙箱：沙箱里工作树是每家智能体都有的一块可写目录，
        实例目录按白名单放回、inbox 不在里面，inbox 对别的会话、别的任务的隔离一点不动；读走 fsio，写从工作树根的句柄逐级确认父目录后原子落位（wfpath，_tmp 下有软链就不拷），
        开工时把 _tmp/<附件目录>/ 写进 info/exclude；私聊附件给不给按要记进去的那件任务自己的来源判（attach_allowed），成员派活的子任务沿用上级记的（attach_inherit）
        箱里的 config.json 是副本（P1b MR6 止血，box_config）：只留钩子和箱内服务通道真读的策略字段（BOX_KEYS），主人和机器人的 ID、webhook 密钥、providers 的 apiKey、设备的主机、凭证、路径和 credential_paths 等不进箱；private.paths 是箱内钩子判私密路径要用的拒绝名单，保留；devices 只留名字和命令匹配，供箱内钩子认出设备命令，租约仍由箱外服务拿真配置校验
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import base64, contextlib, hashlib, importlib.util, json, os, re, shlex, shutil, signal, stat, subprocess, sys, tempfile, time, urllib.parse

tk: object   # tasks.py 加载本模块前放进来
dl, fsio, outbox, res = tk.dl, tk.fsio, tk.outbox, tk.res   # tasks 里一次绑好、不再换的模块
STATE = os.path.join(tk.ROOT, "state")   # 实例状态目录；tasks.py 原来没有这个全局名，拆出的模块经 tk.STATE 取


def _load_wfpath():
    """同目录 wfpath.py。安全路径助手无实例状态：按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享，同一实例只执行一次。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wfpath.py")
    st = os.stat(path)
    key = "yb_wfpath_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


wfpath = _load_wfpath()

__all__ = ["STATE", "_rp", "_fetch_addr", "_pkg_root", "_pkg_roots", "_tool_runtime_scan", "_tool_runtime_roots", "_tool_runtime_link_args", "_ro_mounts", "_under", "_cover", "_box_base", "BoxTooBig", "BoxCantCover", "_fit", "_scope_reads", "private_rules", "is_private", "link_hops", "named_private", "_private_spots", "_private_spot", "_keep_public", "_keep_links", "_tool_names", "_tell_private_tools", "_private_cover", "transcript_dir", "_inst_files", "box_policy", "box_config", "box_files", "attach_private", "attach_allowed", "attach_inherit", "attach_stage", "sandbox", "box_why", "_sandbox", "shell_box", "shell_home", "probe_box", "_scope", "_to_ok", "_to_note", "_outbox_do", "outbox_drain", "_acting", "_outbox_bg", "_outbox_one", "_outbox_ack", "marks_drain", "outbox_has_pending_reply", "_freezer", "freeze_tick", "unit_journal", "unit_result", "lost_text", "alive", "stop", "charge_killed", "tzfmt", "bjtime", "git", "default_branch", "branch_ref", "content_merged", "start_ref", "chat_bucket_of", "is_persistent_chat_worktree", "persistent_chat_worktree_path", "persistent_chat_lock_path", "persistent_chat_agy_manifest", "persistent_clone_box_task", "make_worktree", "clone_git", "clone_fetch", "fetch_spec", "fetch_direct", "fetch_perm_scope", "fetch_perm_lines", "fetch_execute", "_mr_detail", "_mr_lookup_failed", "_fetch_gh_run"]


def _rp(p): return os.path.realpath(tk.X(p))


def _pkg_root(p):
    """node_modules 下的一个文件或目录属于哪个包：从它所在的目录往上找带 package.json 的那层，到包的最外层（node_modules 的下一层，带范围的再下一层：
    @范围/名字 的包最外层是 名字 这一层）还没有就用这一层，不越过 node_modules。不在 node_modules 里、落点就是 @范围 那一层（那是好几个包的目录，不是包），返回空串。"""
    ps = p.split(os.sep)
    if "node_modules" not in ps[1:-1]: return ""
    j = len(ps) - 1 - ps[1:-1][::-1].index("node_modules")   # 离文件最近的那个 node_modules 的下一层（嵌套安装时属于里面那个包）
    if ps[j].startswith("@"): j += 1   # 带范围的包：范围下面那一层才是包，整个 @范围 不放（同范围的别的包也在里面）
    if j >= len(ps): return ""
    top, cur = os.sep.join(ps[:j + 1]), p if os.path.isdir(p) else os.path.dirname(p)   # 软链直指包根目录时 p 自己就是目录
    while len(cur) >= len(top):   # 最多到包的最外层
        if cur == top or os.path.exists(os.path.join(cur, "package.json")): return cur
        cur = os.path.dirname(cur)
    return top


def _pkg_roots_scan(dirs):
    out = []
    for d in dirs:
        if not os.path.isdir(d): continue
        for n in sorted(os.listdir(d)):
            if not os.path.islink(os.path.join(d, n)): continue
            r = tk._pkg_root(os.path.realpath(os.path.join(d, n)))
            if r: out.append(r)
    return out


def _pkg_roots(dirs):
    """放回 PATH 里的目录时，里面的程序是软链、落点在 node_modules 下某个包里的（包管理器全局装的命令多是这样）：只放回那个目录软链是断的，
    包要的 package.json、bin/ 都在包根目录下。把包根目录（_pkg_root）找出来一并放回，只读；不是软链、落点不在 node_modules 里的不管。
    每次现扫不缓存：缓存失效判据只看 PATH 目录本身，链路后段改指会漏（B 的安装前缀没放回、旧 A 的还在），
    而每个任务各自进程里缓存几乎不生效，不值得在沙箱路径上留正确性风险。"""
    return _pkg_roots_scan(dirs)


def _tool_runtime_scan(dirs):
    """PATH 目录里的软链工具真正落在别处时，沿软链落点收窄：返回（要只读放回的文件和安装根，中间软链 -> 原样目标）。
    中间那一环不能用 --ro-bind 放回：bind 会把软链变成落点文件，挂上新 /proc 后 /proc/self/exe 就停在中间路径，
    Node、Python 这类靠自身路径找安装前缀的运行时会起错根。这里只记录这一环，后面用 --symlink 原样重建；
    重建过中间环时落点文件本身、以及落点所在安装前缀（nodejs/current 这类）放回去，不按软链把整个中间目录、家目录或 .local 放回去。"""
    out, links = [], {}
    for d in dirs:
        if not os.path.isdir(d): continue
        names = sorted(os.listdir(d))
        for n in names:
            p = os.path.join(d, n)
            if not os.path.islink(p): continue
            target = os.readlink(p)
            q = target if os.path.isabs(target) else os.path.normpath(os.path.join(d, target))
            seen = set()
            recreated = False
            while q not in seen:
                seen.add(q)
                parent = os.path.dirname(q)
                islink = os.path.islink(q)
                if islink and parent != d: links[q], recreated = os.readlink(q), True   # 只重建这一环本身，不带进整级 alternatives/bin 目录
                if os.path.basename(parent) == "bin":
                    root = os.path.dirname(parent)
                    if os.path.basename(root) not in (".local", "home") and root not in (os.path.sep, os.path.expanduser("~")): out.append(root)
                if not islink:
                    if recreated and os.path.isfile(q): out.append(q)   # 重建的中间环保持软链后落点本身必须在箱里存在；只放这个文件，不放整级目录
                    break
                target = os.readlink(q)
                q = target if os.path.isabs(target) else os.path.normpath(os.path.join(parent, target))
    return out, links


def _tool_runtime_roots(dirs):
    """每次现扫不缓存，原因同 _pkg_roots。"""
    return tk._tool_runtime_scan(dirs)[0]


def _tool_runtime_link_args(links, visible):
    """在箱里重建中间软链。已经在某个放回目录里的不用重建（那级目录本来就允许看，里面原来的软链还在）；
    /proc、/dev 是箱里新挂的虚拟文件系统，不按宿主路径往里造工具链，避免盖住运行面。"""
    return sum((["--symlink", target, p] for p, target in sorted(links.items())
                if not any(tk._under(p, [d]) for d in visible) and not tk._under(p, ["/proc", "/dev"])), [])


def _path_links(p):
    """沿绝对路径 p 解析时经过的软链：返回 [(链接路径, 原样指向)]，按遇到顺序，中间或末尾的软链都算。"""
    parts = [x for x in os.path.normpath(p).split(os.sep) if x]
    cur, hops = os.sep, []
    while parts and len(hops) < 40:
        part = parts.pop(0)
        if part == ".": continue
        if part == "..":
            cur = os.path.dirname(cur) if cur != os.sep else os.sep
            continue
        nxt = os.path.join(cur, part)
        if os.path.islink(nxt):
            tgt = os.readlink(nxt)
            hops.append((nxt, tgt))
            if os.path.isabs(tgt): cur = os.sep
            parts = [x for x in tgt.split(os.sep) if x] + parts
        else:
            cur = nxt
    return hops


def _ro_mounts(roots, open_=()):
    """只读放回清单的收口：一条路径中间或末尾经过软链、而这条软链所在的目录已经被另一条只读挂载整份放回时，
    不按软链路径再挂（往箱里的软链上 bind 会起不来）：改挂它的真实路径；真实路径已经在某个放回目录里就不挂。
    真实路径照样过 _keep_public 的私密检查；落点在放回目录外时把路上没被放回的软链记下来（调用方用 --symlink 原样重建），
    箱子里的软链才不会断。几条触发软链指到同一落点的只挂一份，不互相消掉；一条的落点在另一条落点里面的，只挂外面那层。
    没有父目录挂载的清单原样返回（不改顺序、不改内容）。返回 (路径清单, 要重建的软链)。"""
    roots = [os.path.normpath(p) for p in roots]
    hops = [_path_links(p) for p in roots]
    real = [os.path.realpath(p) for p in roots]
    trig = {}
    for i, p in enumerate(roots):
        for link, _tgt in hops[i]:
            d = os.path.dirname(link)
            if any(j != i and roots[j] != p and tk._under(d, [roots[j]]) for j in range(len(roots)) if os.path.isdir(roots[j])):
                if real[i] != p: trig[i] = real[i]
                break
    kept_trig = set()
    for i, r in trig.items():
        kept, _blocked = tk._keep_public([r], open_)
        if kept: kept_trig.add(i)
    def covered(r, i):
        """落点 r 是不是已经被别的条目整份放回：被放回的目录、别的留下的触发软链的落点盖住就算。落点相同的另一条触发软链不算：
        _under 对相等的路径也回 True，两条指到同一落点的会互相判成“已被对方放回”，一起消掉，落点整条漏挂；它们共用下面去重后的那一份。"""
        for j, p in enumerate(roots):
            if j == i: continue
            if j in trig:
                if j not in kept_trig: continue
                q = trig[j]
                if q == r: continue
            else:
                q = p
            if tk._under(r, [q]): return True
        return False
    out, seen, extra = [], set(), {}
    for i, p in enumerate(roots):
        if i in trig:
            if i not in kept_trig: continue
            r = trig[i]
            if covered(r, i): continue
            q = r
        else:
            q = p
        if q not in seen:
            seen.add(q); out.append(q)
    for i in kept_trig:
        for link, tgt in hops[i]:
            if not any(tk._under(link, [x]) for x in out):
                extra.setdefault(link, tgt)
    return out, extra


def _under(p, ds): return any(p == d or p.startswith(d.rstrip(os.sep) + os.sep) for d in ds)


def _td_lock_paths(td, create=False):
    """任务目录里所有宿主会加 flock 的锁文件：.lock、.outbox.lock、.scope-freeze.lock 以及目录下现有的 *.lock。"""
    names = {".lock", ".outbox.lock", ".scope-freeze.lock"}
    if os.path.isdir(td):
        for root, dirs, files in os.walk(td, followlinks=False):
            for n in dirs + files:
                if n.endswith(".lock"): names.add(os.path.relpath(os.path.join(root, n), td))
    out = []
    for rel in sorted(names):
        p = os.path.join(td, rel)
        if create and not os.path.lexists(p): tk.fsio.append(p, "")
        out.append(p)
    return out


def _cover(p): return ["--tmpfs", p] if os.path.isdir(p) else ["--ro-bind", "/dev/null", p]


def _box_base(bw, hidden):
    """白名单沙箱的空底（MR6 审查后裁定 1，后按真机修正）：不再整机只读。系统侧只放 /usr、/bin、/lib* 这组运行库和程序目录，
    以及 runtime_public 里点名的公共系统文件。/proc 挂一个新的：Node 系程序靠 /proc/self 找工作目录和自身路径，不挂会起不来；
    配合 --unshare-pid，箱里的 proc 只看得到自己的进程，不放回宿主 /proc。/proc/version、/proc/cpuinfo 这两个整机指纹用 /dev/null 盖掉
    （新 proc 是 nodev，读成 Permission denied）；别的 /proc 条目是进程本身要用的运行面，不按整机信息再逐个盖。/etc/passwd 仍不存在。
    家目录、/tmp、/run/user 先盖成空目录，后面只按白名单放回该看的具体路径。"""
    a = [bw, "--dev", "/dev", "--die-with-parent", "--new-session", "--unshare-pid", "--proc", "/proc",
         "--ro-bind", "/dev/null", "/proc/version", "--ro-bind", "/dev/null", "/proc/cpuinfo"]
    if os.path.isdir("/usr"): a += ["--ro-bind", "/usr", "/usr"]
    for d in ("/bin", "/sbin", "/lib", "/lib64", "/lib32"):
        if os.path.islink(d): a += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d) and not tk._under(os.path.realpath(d), ["/usr"]): a += ["--ro-bind", d, d]
    for x in wfpath.RUNTIME_PUBLIC:
        if os.path.exists(x) and not tk._under(os.path.realpath(x), ["/usr"]): a += ["--ro-bind", x, x]
    return a + sum((["--tmpfs", d] for d in hidden), [])


class BoxTooBig(Exception):
    """放回的目录太大，看不全里面有没有私密的。"""


class BoxCantCover(Exception):
    """放回的目录里有盖不住的私密软链接：args 是（目录, 原因）。"""


def _fit(roots, must, reads, keep_cred=(), skip=()):
    """算要盖掉的。太大看不全的、里面有盖不住的私密软链接的目录：必须有的（仓库、工作树、范围-读……）就按失败交回，可有可无的（PATH 里别的目录、sandbox_read）不放回。"""
    roots = list(roots)
    while True:
        try: return roots, tk._private_cover(roots, reads, keep_cred, skip)
        except (tk.BoxTooBig, tk.BoxCantCover) as e:
            root, how = e.args[0], T('收窄范围，或在实例配置里调大 tasks.walk_max')
            why = T('{0} 超过 {1} 个文件和目录（tasks.walk_max），看不全里面有没有私密的', root, tk.WALK_MAX)
            if isinstance(e, tk.BoxCantCover): why, how = e.args[1], T('删掉这个软链接，或收窄范围')
            if root in must: raise RuntimeError(T('{0}，没法放进沙箱：{1}', why, how)) from None
            tk.decide(T('沙箱不放回'), path=root, why=why)
            roots.remove(root)


def _scope_reads(sc):
    """范围-读：建的时候存的是解析过软链接的真实路径。现在解析出来对不上（软链接被换了），这条不放。"""
    out = []
    for r in sc.get("read") or []:
        if os.path.exists(r) and os.path.realpath(r) == r: out.append(r)
        else: tk.decide(T('范围-读不放'), path=r, why=T('路径不在了，或解析出的真实路径和建的时候不一样（软链接被换过）'))
    return out


def private_rules():
    """config.json 的 private.paths 拆成（字面路径的真实路径，正则）。沙箱和工作流路径校验用同一套。"""
    return wfpath.private_rules(tk.CFG)


def is_private(p, rules=None):
    """这个真实路径是不是私密的：在字面私密路径下面，或者被私密正则匹配上。建定时任务的范围检查和沙箱盖哪些目录用同一套。"""
    try: return wfpath.is_private(p, rules or tk.private_rules())
    except ValueError as e:
        tk.decide("private_paths_fail_closed", path=str(p), why=str(e))
        return True   # 配置正则写错时按私密处理：宁可不能用，也不能把边界当不存在


def link_hops(p, hops=40):
    """软链接一环一环指到哪：每一环写的路径、真正走到的路径，最后一个是真实路径。绕圈的、断的走到哪算哪。"""
    return wfpath.link_hops(p, hops)


def named_private(p, rules=None):
    """按写法（不解析软链接）看是不是私密的：自己和每一级上级里有软链接时，链接的名字、链上每一环也算。"""
    try: return wfpath.named_private(p, rules or tk.private_rules())
    except ValueError as e:
        tk.decide("private_paths_fail_closed", path=str(p), why=str(e))
        return True   # 配置正则写错时按私密处理：宁可不能用，也不能把边界当不存在


def _private_spots():
    """放回清单里的工具链不许落进去的私密地方（真实路径）：内置凭据目录、config 的 credential_paths、实例 private.paths 的字面路径、实例的 state。"""
    return [p for p in dict.fromkeys([*(tk._rp(c) for c in tk.CRED), *(tk._rp(c) for c in (tk.CFG or {}).get("credential_paths") or []),
                                      *tk.private_rules()[0], os.path.realpath(os.path.join(tk.ROOT, "state"))]) if p and p != os.sep]


def _private_spot(p):
    """放回清单里的这一项是不是等于或落在私密路径里：是，返回那个私密路径（说给主人用的），不是返回空串。
    真实路径、写法各看一遍（软链落点、中间链按写法记，中间可能带软链）；private.paths 的正则按写法、真实路径和链上每一环找，命中了回正则原文。"""
    x, r = os.path.normpath(tk.X(p)), os.path.realpath(tk.X(p))
    hit = next((s for s in tk._private_spots() if tk._under(r, [s]) or tk._under(x, [s])), "")
    if hit: return hit
    hops = [x, r, *tk.link_hops(x)]
    return next((rx.pattern for rx in tk.private_rules()[1] if any(rx.search(h) or rx.search(h + "/") for h in hops)), "")


def _keep_public(items, open_=()):
    """放回清单（PATH 目录、包根、安装根、软链落点）里等于或落在私密路径里的一律不放回（主幕僚裁定）：这个工具在箱里就用不了，不做“只放回那一个文件”的折中。
    _private_cover 只在凭据目录位于放回目录之下时才盖；放回目录在凭据目录里面时不盖，底座盖掉的家目录会被放回这一截。
    open_ 里列的目录本来就要整份放回（Claude 自己的配置目录、范围-读明确列的），它们下面的照旧。返回 (留下的, 拦下的 [(路径, 私密路径)])。"""
    kept, blocked = [], []
    for p in dict.fromkeys(items):
        s = "" if any(tk._under(os.path.realpath(p), [o]) for o in open_) else tk._private_spot(p)
        if s: blocked.append((p, s))
        else: kept.append(p)
    for p, s in blocked: tk.decide(T('沙箱不放回'), path=p, why=T('装在私密目录 {0} 下', s))
    return kept, blocked


def _keep_links(links, open_=()):
    """中间软链同理：链本身或它指的落点落在私密路径里的不重建。返回 (留下的, 拦下的 [(链, 私密路径)])。
    拦下的每一条和 _keep_public 一样记一条“沙箱不放回”决策日志：_tell_private_tools 压掉 progress 时，箱里为什么用不了这个命令要查得到。"""
    kept, blocked = {}, []
    for q, tgt in links.items():
        s = "" if any(tk._under(os.path.realpath(q), [o]) for o in open_) else tk._private_spot(q) or tk._private_spot(tgt)
        if s: blocked.append((q, s))
        else: kept[q] = tgt
    for q, s in blocked: tk.decide(T('沙箱不放回'), path=q, why=T('装在私密目录 {0} 下', s))
    return kept, blocked


def _tool_names(p, path):
    """因为 p 不放回而在箱里用不了的命令：PATH 目录里哪些可执行的名字（命令本身、它的落点、链上哪一环在 p 下面都算）；同目录的普通文件不算命令。"""
    es = [e for d in path if os.path.isdir(d) for e in (os.path.join(d, n) for n in sorted(os.listdir(d))) if os.path.isfile(e) and os.access(e, os.X_OK)]
    return [os.path.basename(e) for e in es if any(tk._under(h, [p]) for h in (e, *tk.link_hops(e)))]


def _owner_private_chat(o):
    """这个来源聊天是不是主人私聊：记录自带 owner 标记，或聊天号就是服务知道的主人家私聊号（企微这类聊天号等于主人 ID 的渠道）。"""
    if o.get("owner") is True: return True
    cid = o.get("chat_id") or tk.origin_chat_id(o)
    home = tk.owner_home()
    return bool(cid and home.get("chat_id") and cid == home.get("chat_id"))


def _same_origin_chat(a, b):
    """两份来源是不是同一个聊天：先比聊天号（没有聊天号从会话键取）；没有聊天号的同渠道私聊按会话键/渠道比。"""
    ac, bc = a.get("channel") or "", b.get("channel") or ""
    if ac and bc and ac != bc: return False
    ai, bi = a.get("chat_id") or tk.origin_chat_id(a), b.get("chat_id") or tk.origin_chat_id(b)
    if ai and bi: return ai == bi
    ak, bk = a.get("key") or "", b.get("key") or ""
    if ai or bi: return bool(ak and bk and ak == bk)
    return bool((ak and bk and ak == bk) or (ac and ac == bc and a.get("chat_type") == b.get("chat_type") == "p2p"))


def _schedule_creator(t):
    """定时运行任务记的 schedule 对应的定时记录（scheduler.py:718-720 只把原聊天抄进 origin，创建者主人身份留在 creator 上）。"""
    ref = t.get("schedule") or ""
    return (tk._mod("scheduler").by_ref(ref) or {}) if ref else {}


def _quiet_private_hint(t):
    """这句私密目录工具提醒要不要压掉：只压明确不是主人私聊的会话。群聊压；非主人的同事私聊压；
    主人私聊、负责人替主人私聊拆出的子任务（派活人不是主人，但树上那件根任务是主人私聊发起的）、主人私聊建的定时运行照旧提醒一次；
    同事私聊建的定时运行、同事私聊子任务也压掉；没有来源的老记录和测试任务照旧提醒一次。
    是私聊还是群一律经 tk.origin_place 取（仓库唯一来源入口，不手读 chat_type）：只有 chat_id 没写 chat_type、又不是主人私聊的来源，
    origin_place 按群判，这里照样压掉，别把宿主私密目录路径广播出去。"""
    o = t.get("origin") if isinstance(t.get("origin"), dict) else {}
    if not (o.get("chat_id") or o.get("key") or o.get("message_id")): return False   # 没有来源（或只有渠道）的老记录：照旧提醒一次，不按补出来的去处压
    if tk.origin_place(o, t)["chat_type"] != "p2p": return True   # 群聊、只有聊天号看不出私聊的非主人来源：不广播宿主目录
    req = t.get("requester") if isinstance(t.get("requester"), dict) else {}
    if t.get("schedule"):
        if o.get("owner") is True or req.get("owner") is True or _owner_private_chat(o): return False
        sc = _schedule_creator(t)
        if sc:
            cr = sc.get("creator") if isinstance(sc.get("creator"), dict) else {}
            co = cr.get("origin") if isinstance(cr.get("origin"), dict) else {}
            if cr.get("owner") is True and (not co or _same_origin_chat(co, o)): return False   # 定时运行建在主人私聊
            return True   # 同事私聊建的定时运行：不把宿主目录结构广播给同事
        if o.get("owner") is False or req.get("id") in ("schedule", "trigger"): return True
        return False   # 没有定时记录的直造老记录/测试任务：没有明确同事证据照旧提醒一次
    if req.get("owner") is True or _owner_private_chat(o): return False
    root = tk.root_task(t) or t
    if root.get("id") == t.get("id"): return True   # 非主人同事私聊：不把宿主目录结构广播给同事
    ro = root.get("origin") if isinstance(root.get("origin"), dict) else {}
    rreq = root.get("requester") if isinstance(root.get("requester"), dict) else {}
    if tk.origin_place(ro, root)["chat_type"] != "p2p" or not (rreq.get("owner") is True or _owner_private_chat(ro)): return True
    cid, rid = o.get("chat_id") or tk.origin_chat_id(o), ro.get("chat_id") or tk.origin_chat_id(ro)
    if not cid: return False   # 子任务来源没写聊天号：随根任务主人私聊
    if not rid: return not _same_origin_chat(o, ro)
    return bool(cid != rid or (o.get("channel") and ro.get("channel") and o.get("channel") != ro.get("channel")))   # 明确指向另一条同事私聊时压掉


def _tell_private_tools(t, blocked, path):
    """工具链落在私密目录下、箱里用不了：给主人说一句人话（任务回报里的一条）。每次搭箱都会走到这里：同一个任务同一句话只说一次。
    其他智能体 CLI（不是当前任务所用的）落在私密目录里不广播；普通工具在群聊和非主人同事私聊里也不把宿主目录结构作为 progress 广播。
    压掉的每一项在 _keep_public/_keep_links 里已经记过一条“沙箱不放回”的决策日志，这里只不再写 progress。"""
    home = tk._rp("~")
    ag = tk.agent_of(t)
    current = ag.name if ag is not None else None
    other_agents = {n for n in (tk.agents.AGENTS or {}) if n != current}
    for p, s in blocked:
        names = list(dict.fromkeys(tk._tool_names(p, path)))
        if not names:
            names = [os.path.basename(p)]
        filtered = [n for n in names if n not in other_agents]   # 其他智能体的 CLI：不让这个任务替它报
        if not filtered: continue   # 决策日志已有这一项，不写 progress
        text = T('{0} 装在私密目录 {1} 下，带范围的成员在沙箱里用不了它；要用请装到别处',
                 T('、').join(filtered), s.replace(home, "~", 1) if s.startswith(home + os.sep) else s)
        if _quiet_private_hint(t): continue   # 决策日志已有这一项，不写 progress
        if not any(e.get("private_tool") == p for e in tk.events(t["id"])): tk.event(t["id"], "progress", text, private_tool=p)   # 按放回目录（机器值）去重，不拿译文比


def _private_cover(roots, reads, keep_cred=(), skip=()):
    """放回的目录里要盖掉的：私密路径（字面路径整机都盖；正则写的在放回的目录树里找）和凭据。
    范围-读明确列的私密目录不盖；只列了私密目录下面的子目录，就盖整个目录、只绑回列的那个；列了父目录不算放开里面的私密子目录。
    软链接：名字（或链上哪一环）算私密，就盖它的真实路径，从链接、从真实路径都看不到；断的没东西可看，不管；
    真实路径里有沙箱少不了的（指向仓库自己、上级目录、实例目录、系统目录），盖了就没法跑，抛 BoxCantCover。
    一个目录超过 tasks.walk_max 条、看不全，抛 BoxTooBig：看不全就不能说盖全了，不能放回。"""
    lits, rx = rules = tk.private_rules()
    open_ = [r for r in reads if tk.is_private(r, rules)]   # 范围-读明确列的私密目录
    cover = set()
    need = list(dict.fromkeys([*roots, tk.ROOT, os.path.realpath(sys.prefix), "/usr", "/dev", *(os.path.realpath(x) for x in wfpath.RUNTIME_PUBLIC),
                               *(tk._rp(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d)]))
    def add(p):
        if not tk._under(p, open_): cover.add(p)
    def add_link(q, root):
        hops = [q] + tk.link_hops(q)
        if not any(x.search(h) or x.search(h + "/") for h in hops if not tk._under(h, open_) for x in rx): return   # 放开的私密目录里面的链接，路径都带着私密名字，不算
        p = hops[-1]
        if p in reads or not os.path.exists(p) or tk._under(p, ["/proc", "/dev"]): return   # 明确列了落点的；断的、绕圈的；箱里的 /proc、/dev 是新挂的
        hit = next((n for n in need if n not in reads and tk._under(n, [p])), None)
        if not hit and tk._under(p, [tk.ROOT]) and not tk._under(p, roots): hit = p   # 实例目录里放回的就是沙箱要用的
        if hit: raise tk.BoxCantCover(root, T('{0} 是私密名字的软链接，指向 {1}，盖掉它沙箱就没法跑（里面有 {2}），盖不住', q, p, hit))
        add(p)
    for p in lits:
        if os.path.exists(p): add(p)
    for root in dict.fromkeys(roots) if rx else ():
        n, stack = 0, [root] if os.path.isdir(root) else []
        while stack:   # node_modules、.venv、.git 也找：里面一样能放私密目录
            try: es = list(os.scandir(stack.pop()))
            except OSError: continue
            n += 1
            for e in es:
                q = e.path
                if e.is_symlink(): n += 1; add_link(q, root); continue
                try: isdir = e.is_dir()
                except OSError: isdir = False
                if isdir:
                    if q in skip: continue
                    if any(x.search(q) or x.search(q + "/") for x in rx): add(q)
                    else: stack.append(q)
                else:
                    n += 1
                    if any(x.search(q) for x in rx): add(q)
            if n > tk.WALK_MAX: raise tk.BoxTooBig(root)
    for c in list(tk.CRED) + list((tk.CFG or {}).get("credential_paths") or []):
        p = tk._rp(c)
        if p in keep_cred or not os.path.lexists(p) or not tk._under(p, roots): continue
        add(p)
    # 先盖整个私密目录，再只绑回范围-读明确列的子目录。按深浅排：父目录先盖，绑回来的子目录里该盖的后盖
    back = [r for r in dict.fromkeys(reads) if any(r != p and tk._under(r, [p]) for p in cover)]
    steps = [(p.count(os.sep), p, tk._cover(p)) for p in cover] + [(r.count(os.sep), r, ["--ro-bind", r, r]) for r in back]
    return sum((a for _, _, a in sorted(steps, key=lambda x: x[:2])), [])


def transcript_dir(path):
    """Claude 存这个工作目录会话记录的地方（Claude 配置目录的 projects 下，按路径把非字母数字换成横线）。"""
    return os.path.join(tk._rp("~/.claude"), "projects", wfpath.claude_project_slug(path))


def _inst_files():
    """沙箱里放回的实例文件（白名单）：新加的文件默认看不到，要放回就写进 INST_KEEP。config.json 在单子上，但放回的是副本（box_config），不是原件。"""
    ps = [os.path.join(tk.ROOT, n) for n in sorted(os.listdir(tk.ROOT)) if n.endswith(".py")] + [os.path.join(tk.ROOT, n) for n in tk.INST_KEEP] + [tk.RULES]
    return [p for p in ps if os.path.exists(p)]


# 箱里的 config.json 副本只留这些键（P1b MR6 止血）：实例钩子和箱内的服务通道（tasks.py handback、send 这类）在箱里真读的策略字段，逐个读代码、在真 bwrap 里对过。
# 新加的键默认不进箱，钩子或箱内命令要读新的配置先在这里登记；没登记的（主人和机器人的 ID、webhook 密钥、providers 的 apiKey、云端环境 ID、渠道配置……）一律不进箱。
# devices 只留 BOX_DEVICE 点名的判定字段（MR6 审查后补充裁定）：箱内钩子靠名字和命令匹配认出设备命令；主机、凭证、路径、reset/release 命令和 credential_paths 不进箱，
# 租约和动作仍由箱外服务拿真配置校验。箱里认不出设备命令时按失败关闭，不能直接放行。
# private.paths 保留（MR6 箱内配置副本裁定）：它是拒绝名单、不含密钥；箱内进程连着钩子一起跑时，钩子要靠它继续拒读私密路径。
BOX_KEYS = ("language", "service_name", "private", "deny_extra", "add_dirs", "team", "command_guard", "irreversible",
            "identity", "cross_im_read", "mcp_open_to", "devices", "delivery", "tasks")
BOX_SUB = {"team": ("workflow",), "tasks": ("identity_fallback", "outbox_wait_s")}   # 这两个再往下只留点名的：tasks.agents（providers 的 apiKey）、tasks.cloud 不进箱
BOX_DEVICE = ("name", "match")   # 设备钩子判定“这是不是设备命令”用的：设备名和调用命令正则；其余字段不进箱


def box_policy(c):
    """config 里箱里用得着的部分：顶层只留 BOX_KEYS，BOX_SUB 点名的再往下只留几项。其余的丢掉。
    c 是读出来的整份 config（顶层不是对象时 tasks.py 早就起不来，这里不兜底）。"""
    out = {k: c[k] for k in BOX_KEYS if k in c}
    for k, names in BOX_SUB.items():
        if isinstance(out.get(k), dict): out[k] = {n: out[k][n] for n in names if n in out[k]}
    if "devices" in out:
        ds = out["devices"]
        out["devices"] = [{n: d[n] for n in BOX_DEVICE if n in d} if isinstance(d, dict) else {} for d in ds] if isinstance(ds, list) else {}
    return out


def box_config(t):
    """给沙箱看的 config.json 副本：只留钩子和箱内服务通道要用的策略字段（box_policy），原文件不进箱，没配 webhook 密钥时也是副本。
    返回副本的路径。读不了、写不成让错抛出去，sandbox 按搭不成处理（不挂原文件）。"""
    with open(tk.CFG_PATH, encoding="utf-8") as f: c = json.load(f)
    p = os.path.join(tk.tdir(t["id"]), "config.box.json")
    fsio.write(p, json.dumps(tk.box_policy(c), ensure_ascii=False, indent=1))
    return p


def box_files(t, no_claude=False):
    """沙箱里可写的本任务文件：发件箱；~/.claude.json 的副本（Claude 会写它，写进副本，不碰真的）。锁文件也先建好，箱里要盖掉。"""
    d = tk.tdir(t["id"])
    fs = {n: os.path.join(d, n) for n in ("outbox.jsonl", "claude.json", ".lock", ".outbox.lock") if not (no_claude and n == "claude.json")}
    for n, f in fs.items():
        if n == "claude.json":
            try:
                with open(tk._rp("~/.claude.json"), encoding="utf-8") as fh: txt = fh.read()
            except OSError: txt = "{}"
            fsio.write(f, txt)
        else: fsio.append(f, "")
    return fs


def attach_private(p):
    """这个落盘路径是不是主人私聊里收到的附件（实例 inbox/private/ 下）：只给主人私聊发起的任务，别的会话发起的任务不带。"""
    return tk._under(os.path.realpath(tk.X(p)), [os.path.join(os.path.realpath(tk.ROOT), "inbox", "private")])


def attach_allowed(t, f):
    """这份附件能不能记到这件任务上（t 是任务记录，或是建任务时那一份字段）。主人私聊里的附件只给主人私聊发起的任务：按任务自己的记录判——
    发起人是主人本人（requester.owner）、来源是私聊（origin.chat_type），不看这一条消息是从哪个会话来的。主人事后从私聊补的私聊附件，进不了群聊发起的任务。
    别的附件不限。附件按来源会话登记，就是这一条：登记进哪件任务，由那件任务的来源定。"""
    return not tk.attach_private(f) or bool((t.get("requester") or {}).get("owner") and tk.origin_place(t.get("origin"), t)["chat_type"] == "p2p")


def attach_inherit(parent, t):
    """上级任务（parent）记的附件里，下级任务（t）沿用的：负责人再派活时子任务带上父任务的附件登记，开工时照常拷进自己的工作树、写进提示。
    成员派活的合成消息不带主人身份，私聊附件按上级自己的来源判；下级任务的来源会话要跟上级是同一个（成员派活时来源照上级的抄）。"""
    po, o = parent.get("origin") or {}, t.get("origin") or {}
    if (po.get("channel"), po.get("chat_id")) != (o.get("channel"), o.get("chat_id")): return []
    return [f for f in dict.fromkeys(parent.get("attachments") or []) if f and tk.attach_allowed(parent, f)]


def _attach_exclude(wt, rel):
    """把工作树里的 _tmp/<附件目录>/ 写进这个工作树自己的 info/exclude：成员 git add . 时不把附件加进索引（它是材料，不进版本库）。
    位置问 git（rev-parse --git-path info/exclude）；已经有这一行不重写。逐级确认父目录后原子写（wfpath.write_atomic）：工作树里的 .git 是成员写得着的地方，不跟着软链写。
    返回写不成的原因（写好了是空串），写的时候出的错照常抛：都由 attach_stage 记进决策日志，不悄悄算附件拷成了。"""
    line = "/".join(rel) + "/"
    r = tk.git(wt, "rev-parse", "--git-path", "info/exclude")
    if r.returncode != 0 or not r.stdout.strip(): return "git rev-parse --git-path info/exclude failed: " + (r.stderr.strip() or "git printed no path")[-200:]
    p = r.stdout.strip()
    path = os.path.realpath(p if os.path.isabs(p) else os.path.join(wt, p))
    old = fsio.read(path) if os.path.lexists(path) else b""
    if line.encode("utf-8") in old.splitlines(): return ""
    wfpath.write_atomic(path, old + (b"" if not old or old.endswith(b"\n") else b"\n") + line.encode("utf-8") + b"\n", create_parent=True)
    return ""


def attach_stage(t):
    """任务记的附件（attachments：实例 inbox 里的落盘路径）拷进工作树的 _tmp/<附件目录>/。为什么拷而不挂：沙箱里只有工作树是每家智能体都有的一块，
    实例目录按白名单放回、inbox 不在里面，inbox 对别的会话、别的任务的隔离一点不动；工作树删了附件跟着走。
    落盘只从工作树根的句柄往下逐级打开（wfpath）：_tmp、_tmp/<附件目录> 哪一级被换成软链、不是目录，就不拷，不跟着写出去；
    工作树里同名的那份不是普通文件（软链、硬链接）也不当它已经在。同名的已经在就不重拷（每一段开工都调）；原文件不在了的返回说明。
    返回 (工作树里的路径, 没拷成的文件名)。"""
    srcs = t.get("attachments") or []
    if not srcs or not t.get("worktree") or not os.path.isdir(tk._rp(t["worktree"])): return [], []
    rel = ("_tmp", tk.tr("files.dir"))
    try: rfd = wfpath.root_fd_of(tk._rp(t["worktree"]))   # 工作树根按真实路径开：它上面的软链是服务自己建工作树时就有的，不算；往下的一级都不跟
    except OSError: return [], [os.path.basename(s) for s in srcs]
    try:
        try: why = _attach_exclude(t["worktree"], rel)
        except (OSError, ValueError) as x: why = f"{type(x).__name__}: {x}"   # 排除没写进去不算附件没拷成，但也不吞：原因记进决策日志
        if why: tk.decide("attach_exclude", task=tk.ref(t), why=why)
        out, bad = [], []
        for s in srcs:
            name = os.path.basename(s)
            try:
                wfpath.mkdir_at(rfd, "/".join(rel))   # 逐级确认 _tmp、_tmp/<附件目录> 是真目录（缺的建出来）：哪一级是软链、不是目录就拒
                pfd, _, shown = wfpath.parent_rel(rfd, "/".join(rel) + "/" + name)
                try: have = wfpath.check_target(pfd, name, shown) is not None   # 已经有的那份是普通文件、不是链接才算在
                finally: os.close(pfd)
                if not have: wfpath.write_atomic_at(rfd, "/".join(rel) + "/" + name, fsio.read(s), create_parent=True)
                out.append(os.path.join(t["worktree"], *rel, name))
            except (OSError, ValueError): bad.append(name)
        return out, bad
    finally: os.close(rfd)


def sandbox(t, inst=True):
    """定时运行的沙箱，验证命令也在里面跑：不再整机只读，系统侧只放运行库和点名的公共文件；家目录、/tmp、/run/user 盖掉，只放回该看的（实例目录按白名单、仓库、
    范围-读、PATH、Claude 自己），可写的只有工作树（独立的 clone）、本任务的发件箱、本任务自己的会话记录目录（加 ~/.claude.json 的副本）。
    投递、动作、设备租约、收件箱回执都写进发件箱，服务在箱外按范围校验后执行。私密路径和凭据最后盖。
    不是定时任务返回 []；要沙箱却做不到返回 None，原因在 box_why(t)。
    沙箱开不开看范围种类，不只看有没有范围文件（P1b MR3）：默认成员的默认范围没有成员级读边界，在 Claude 下不套 bwrap（跟没有范围时一样）；
    别家的智能体本来就在沙箱里跑，带着默认范围照样搭。带 _git_probe_sandbox 的副本（盘上是 clone 的持久对话工作区经 persistent_clone_box_task）
    跳过范围早退，直接走最小探针沙箱（不挂 Claude 凭据和实例状态），搭不成返回 None（失败关闭）。
    带 _force_sandbox 的副本同样不受早退限制。inst=False 是钩子改写 shell 进的箱（shell_box）：不放实例目录。"""
    if not t.get("_git_probe_sandbox"):
        if not t.get("scope"): return []
        if not t.get("_force_sandbox") and not tk.agent_of(t).boxed and tk.default_scope(t): return []
    try: return tk._sandbox(t, False if t.get("_git_probe_sandbox") else inst)
    except (RuntimeError, OSError, ValueError) as e:
        tk.BOX_WHY[t["id"]] = str(e); return None


def box_why(t): return tk.BOX_WHY.get(t["id"]) or T('本机没有 bwrap 或范围文件读不了')


def shell_home(t):
    """改写 shell 进箱时箱内 HOME：每个任务一份空目录，不暴露主人或实例的家目录。"""
    return os.path.join(tk.tdir(t["id"]), "shell-home")


def shell_box(t):
    """钩子改写 shell 进的箱（P1b MR6）：和这一轮的沙箱由同一份范围派生（仓库、工作树、范围-读、PATH、运行时、私密路径和凭据照样盖），
    但不放实例目录：state、logs、config.json 在这个箱里一概看不到。跟服务说话的通道命令（tasks.py handback 这类）不改写，照旧在箱外跑。
    搭不成和 sandbox 走同一条失败路径：返回 None，原因在 box_why(t)。"""
    return tk.sandbox(t, inst=False)


def _sandbox(t, inst=True):
    bw = shutil.which("bwrap")
    if not bw: raise RuntimeError(T('本机没有 bwrap（apt install bubblewrap）'))
    path = [tk._rp(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    if t.get("_git_probe_sandbox"):   # 持久 clone 的 git 探针：最小沙箱，不挂 Claude 凭据、实例状态和任务文件
        home = tk._rp("~")
        hidden = [d for d in (home, tk._rp("/tmp"), "/run/user") if os.path.isdir(d)]
        wt, repo = tk._rp(t["worktree"]), tk._rp(t["repo"])
        runtime_roots, runtime_links = tk._tool_runtime_scan(path)
        chain, blocked = tk._keep_public(path + tk._pkg_roots(path) + runtime_roots)
        runtime_links, lost = tk._keep_links(runtime_links)
        broad = {os.path.realpath(x) for x in ("/", "/home", "/tmp", "/var", "/etc", home, tk._rp("/tmp"))}
        ro = [p for p in dict.fromkeys([repo] + chain) if os.path.exists(p) and not tk._under(p, ["/usr"]) and p not in broad]
        ro, extra_links = tk._ro_mounts(ro)
        ro = [p for p in ro if os.path.exists(p) and not tk._under(p, ["/usr"]) and p not in broad]
        if extra_links:
            extra_links, lost_more = tk._keep_links(extra_links)
            runtime_links.update(extra_links); lost = list(lost) + list(lost_more)
        keep, cover = tk._fit(ro + [wt], [repo, wt], ())
        if blocked or lost: tk._tell_private_tools(t, blocked + lost, path)
        ro = [p for p in keep if p in ro]
        link_args = tk._tool_runtime_link_args(runtime_links, ro + ["/usr"])
        a = tk._box_base(bw, hidden) + sum((["--ro-bind", p, p] for p in ro), []) + ["--tmpfs", tk.ROOT]
        if tk._under(repo, [tk._rp(tk.ROOT)]): a += ["--ro-bind", repo, repo]
        return a + ["--bind", wt, wt] + link_args + cover + ["--setenv", "YB_IN_BOX", "1", "--remount-ro", tk.ROOT]
    try:
        with open(t["scope"]) as f: sc = json.load(f)
    except (OSError, ValueError): raise RuntimeError(T('范围文件读不了')) from None
    home, cdir = tk._rp("~"), tk._rp("~/.claude")
    hidden = [d for d in (home, tk._rp("/tmp"), "/run/user") if os.path.isdir(d)]
    reads = tk._scope_reads(sc)
    wt, repo = tk._rp(t["worktree"]), tk._rp(t["repo"])
    ag = tk.agent_of(t)
    cls = [] if ag.boxed else [os.path.dirname(os.path.realpath(os.path.join(d, "claude"))) for d in path if os.path.exists(os.path.join(d, "claude"))]
    extra = [tk._rp(x) for x in tk.T.get("sandbox_read") or []]   # 实例配置里额外只读放回的（装在家目录里的 MCP 服务器、工具链）
    ro = [repo, *(ag.reads() if ag.boxed else [cdir])] + reads + [os.path.realpath(sys.prefix)] + extra
    runtime_roots, runtime_links = tk._tool_runtime_scan(path)
    # 工具链（PATH 目录、包根、安装根、软链落点、中间链）落在私密路径里的一律不放回（_keep_public）；本来就整份放回的目录下面的照旧
    whole = (ag.reads() if ag.boxed else [cdir]) + reads + extra
    chain, blocked = tk._keep_public(path + cls + tk._pkg_roots(path) + runtime_roots, whole)
    runtime_links, lost = tk._keep_links(runtime_links, whole)
    cls = [c for c in cls if c in chain]
    ro += chain   # npm 包根和 node 这类版本化运行根：软链才走得通
    broad = {os.path.realpath(x) for x in ("/", "/home", "/tmp", "/var", "/etc", home, tk._rp("/tmp"))}
    ro = [p for p in dict.fromkeys(ro) if os.path.exists(p) and not tk._under(p, ["/usr"]) and p not in broad]
    ro, extra_links = tk._ro_mounts(ro, whole)
    ro = [p for p in ro if os.path.exists(p) and not tk._under(p, ["/usr"]) and p not in broad]
    if extra_links:
        extra_links, lost_more = tk._keep_links(extra_links, whole)
        runtime_links.update(extra_links); lost = list(lost) + list(lost_more)
    covered = [] if ag.boxed else [os.path.join(cdir, d) for d in tk.CLAUDE_STATE]   # 反正整个盖掉，不用看里面
    keep, cover = tk._fit(ro + [wt], [repo, wt, *([] if ag.boxed else [cdir]), *reads, *cls, os.path.realpath(sys.prefix)], reads, () if ag.boxed else (cdir,), covered)
    if blocked or lost: tk._tell_private_tools(t, blocked + lost, path)   # 箱搭得成才说：这些工具箱里用不了，给主人一句人话
    ro = [p for p in keep if p in ro]
    link_args = tk._tool_runtime_link_args(runtime_links, ro + ["/usr"])
    a = tk._box_base(bw, hidden) + sum((["--ro-bind", p, p] for p in ro), [])
    if not inst:   # 钩子改写 shell 进的箱（shell_box）：实例目录整个盖掉、什么都不放回，可写的只有工作树和本任务的箱内 HOME
        a += ["--bind", wt, wt, "--tmpfs", tk.ROOT]
        td = tk.tdir(t["id"])
        if os.path.isdir(td):
            a += ["--ro-bind", td, td]   # 本任务目录：提示、范围文件和箱内 HOME 的位置可见；config/state/logs 不在里面
            for p in _td_lock_paths(td, create=True):   # 所有宿主会加 flock 的锁文件都盖成 /dev/null：只读文件也能加锁，箱里占着锁就能卡住服务
                a += ["--ro-bind", "/dev/null", p]
        sh = tk.shell_home(t); os.makedirs(sh, mode=0o700, exist_ok=True); os.chmod(sh, 0o700)
        a += ["--bind", sh, sh]
        for w in tk.T.get("sandbox_write") or []:
            w = tk._rp(w); os.makedirs(w, exist_ok=True); a += ["--bind", w, w]
        return a + sum((["--tmpfs", p] for p in covered if os.path.isdir(p)), []) + link_args + cover + ["--remount-ro", td, "--remount-ro", tk.ROOT]
    # 实例目录盖掉，按白名单放回：代码、钩子、角色、动作定义、守则、配置；别的（inbox 里的附件、logs、旁听名单、_tmp……）都看不到
    inside = [p for p in (repo if tk._rp(tk.ROOT) != repo else os.path.join(repo, ".git"), ) if tk._under(p, [tk._rp(tk.ROOT)]) and os.path.exists(p)]
    # config.json 不按白名单放回原件，下面挂副本（钩子和箱内服务通道读的策略字段以外的一律不进箱：ID、密钥、apiKey、云端环境 ID）
    a += ["--tmpfs", tk.ROOT] + sum((["--ro-bind", p, p] for p in [*tk._inst_files(), *inside] if p != tk.CFG_PATH), [])
    hub = os.path.join(tk.ROOT, "skillhub")
    try:
        hfd = wfpath.open_dir_fd(hub); os.close(hfd); hub_safe = True
    except (OSError, ValueError): hub_safe = False
    if hub_safe: a += ["--ro-bind", hub, hub]
    a += ["--ro-bind", tk.box_config(t), tk.CFG_PATH]   # 外部事件的密钥不进箱：箱里能连本机端口，拿到密钥就能伪造事件
    a += ["--bind", wt, wt]   # 工作树是独立的 clone：只写它自己的 .git，主仓库的 .git 随仓库整个只读
    st = os.path.join(tk.ROOT, "state")
    fs = tk.box_files(t, ag.boxed)
    a += ["--tmpfs", st] + sum((["--ro-bind", p, p] for p in dict.fromkeys(x for x in (tk.tdir(t["id"]), os.path.dirname(t["scope"])) if os.path.isdir(x))), [])
    vis = os.path.join(st, "gh-visibility.json")   # 仓库可见性缓存（只有仓库地址、公开还是私有、时间）只读放进箱：箱里的 tasks.py mr 先自己判可见性，私有、内部仓库不等服务扫
    if os.path.isfile(vis) and not os.path.islink(vis): a += ["--ro-bind", vis, vis]
    a += ["--bind", fs["outbox.jsonl"], fs["outbox.jsonl"]] + ([] if ag.boxed else ["--bind", fs["claude.json"], os.path.join(home, ".claude.json")])
    a += sum((["--ro-bind", "/dev/null", p] for p in _td_lock_paths(tk.tdir(t["id"]), create=True)), [])   # 只读文件也能加锁：所有 *.lock 都遮住，看得见就能占着锁卡住服务
    for w in tk.T.get("sandbox_write") or []:   # 实例配置里额外给定时运行写的目录（构建缓存之类）
        w = tk._rp(w); os.makedirs(w, exist_ok=True); a += ["--bind", w, w]
    a += sum((["--tmpfs", p] for p in covered if os.path.isdir(p)), []) + link_args + cover   # 软链先重建、私密后盖：冲突时私密边界赢，工具宁可不可用
    if ag.boxed: return a + ag.binds(tk._me(), t) + ["--setenv", "YB_IN_BOX", "1", "--remount-ro", st, "--remount-ro", tk.ROOT]   # 别家的智能体看不到 Claude 的登录态和会话
    rf = tk.rules_for_task(t)   # 拼了常驻提示词的守则在 state/prompts/，state 盖掉了，单独放回（#103）
    if rf != tk.RULES and os.path.isfile(rf): a += ["--ro-bind", rf, rf]
    own = tk.transcript_dir(wt); os.makedirs(own, exist_ok=True)
    same = lambda x: (t.get("schedule") and x.get("schedule") == t["schedule"]) or (t.get("member") and x.get("member") == t["member"]) \
        or (t.get("schedule") and tk.sibling_key(x) == tk.sibling_key(t))
    prior = [tk.transcript_dir(x["worktree"]) for x in tk.all_tasks() if x["id"] != t["id"] and x.get("worktree") and same(x)]
    a += sum((["--ro-bind", p, p] for p in dict.fromkeys(prior) if os.path.isdir(p)), [])   # 同一个定时任务、同一个成员之前的运行：分叉、续接要读
    # 最后把盖在实例目录和 state 上的 tmpfs 变只读：放不进假的模块文件让钩子导入；箱里写状态直接报错，不会“写成了”其实没人看见
    return a + ["--bind", own, own, "--setenv", "YB_IN_BOX", "1", "--remount-ro", st, "--remount-ro", tk.ROOT]


def probe_box(scope_path, repo=None, files=()):
    """探针的沙箱（方案 6.6“探针也在范围里”）：探针不经过钩子，所以默认什么都看不到，只放回该看的。
    不再整机只读；家目录、/tmp、/run/user、docker.sock 盖掉；再只读放回范围里的目录、仓库、探针命令提到的文件和 PATH 里的目录；
    放回的目录里的私密路径（字面和正则）、凭据和实例目录照样盖掉。读不到范围文件或没有 bwrap 返回 None。"""
    bw = shutil.which("bwrap")
    try:
        with open(scope_path) as f: sc = json.load(f)
    except Exception: return None
    if not bw: return None
    reads = tk._scope_reads(sc)
    hidden = [d for d in (tk._rp("~"), tk._rp("/tmp"), "/run/user") if os.path.isdir(d)]
    path = [tk._rp(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    files = [f for f in (os.path.realpath(x) for x in files) if tk._under(f, reads + [tk._rp(repo)] * bool(repo))]   # 探针提到的文件只认仓库和范围-读里的
    broad = {os.path.realpath(x) for x in ("/", "/home", "/tmp", "/var", "/etc", tk._rp("~"), tk._rp("/tmp"))}
    runtime_roots, runtime_links = tk._tool_runtime_scan(path)
    # 工具链落在私密路径里的一律不放回，和任务的沙箱同一条规矩（_keep_public）；探针没有任务可回报，只记决策日志
    chain, _ = tk._keep_public(path + tk._pkg_roots(path) + runtime_roots, reads)
    runtime_links, _ = tk._keep_links(runtime_links, reads)
    back = [p for p in dict.fromkeys(reads + [tk._rp(repo)] * bool(repo) + files + chain)
            if os.path.exists(p) and not tk._under(p, ["/usr"]) and p not in broad]
    back, extra_links = tk._ro_mounts(back, reads)
    back = [p for p in back if os.path.exists(p) and not tk._under(p, ["/usr"]) and p not in broad]
    if extra_links:
        extra_links, _lost = tk._keep_links(extra_links, reads)
        runtime_links.update(extra_links)
    try: back, cover = tk._fit(back, reads + [tk._rp(repo)] * bool(repo) + files, reads)
    except ValueError as e:
        tk.decide("probe_box_failed", why=str(e)[:300])
        return None   # 配置正则写错：探针按跑不了处理，调用方提醒主人；不能抛出去拖垮同一拍别的定时任务
    link_args = tk._tool_runtime_link_args(runtime_links, back + ["/usr"])
    return tk._box_base(bw, hidden) + sum((["--ro-bind", p, p] for p in back), []) + link_args + cover + ["--tmpfs", tk.ROOT]


def _scope(t):
    try:
        with open(t.get("scope") or "") as f: return json.load(f)
    except (OSError, ValueError): return {}


def _ref_time(t):
    """范围里的“发给”是建这条定时任务的时候写下的。返回那个时间；触发器记录删了、没建档时间的返回 None（按“建立时间不知道”办：
    by_ref 对不知道时间的名字引用一律不认）。读触发器记录出错就让错抛出去，这次投递不办，不把“读不到”当成“不知道”。"""
    return (tk._mod("scheduler").by_ref(t.get("schedule") or "") or {}).get("created") or None


def _to_ok(t, to):
    """定时运行只能投给范围里的“发给”（和只进记录的）。返回这次实际该投给谁（给 dl.submit 的写法）：不是定时运行、照写的投就行的返回 None；不合规矩抛 ValueError。
    范围里的“发给”是存下来的引用（成员的键）：投给谁以它为准，不按任务里写的名字重新找人（名字会换、会给别人）。
    任务里写的 to 对得上这条引用才放行：写的是它指的成员现在的名字、改名前的名字、=键；它指的成员退场了，写“上级”“主控”也行。
    它指的成员退场了、或者名字给了后来才建的成员（不认）：交上级（members.ref_dest、scoped_target）。没有所属成员的老定时任务只认一字不差。"""
    if not t.get("schedule"): return None   # 沙箱里的普通任务：投给谁照普通任务的规矩
    allow = tk._scope(t).get("to") or "主控"
    s = {"project": t.get("project")}
    if (to or "").strip() == "记录": return (to or "").strip()   # 只进记录的照写的投
    m = tk.members.get(tk._me(), t.get("member")) if t.get("member") else None
    r = tk.members.ref_dest(tk._me(), m, allow, at=_ref_time(t)) if m and dl.parse_target(to, s) else {}
    if r: return tk.members.scoped_target(tk._me(), m, to, r, at=_ref_time(t))
    if not dl.parse_target(to, s) or dl.parse_target(to, s) == dl.parse_target(allow, s): return None
    raise ValueError(T('这个定时任务只能投给 {0}（范围里的“发给”），没送', allow))


def _to_note(t):
    """定时运行的范围里那条“发给”有没有要说明的（它指的成员退场了、名字给了后来才建的成员）：有就返回那段话，跟着投递的回执一起给任务。"""
    if not t.get("schedule"): return ""
    m = tk.members.get(tk._me(), t.get("member")) if t.get("member") else None
    return (tk.members.ref_dest(tk._me(), m, tk._scope(t).get("to") or "", at=_ref_time(t)) or {}).get("note") or "" if m else ""


def _outbox_do(t, r):
    """箱里的一条请求：按任务记录的身份、任务的范围校验后执行。返回回执文字，不该做的抛 ValueError。
    r 是信封加正文；交给命令执行器前剥掉发件箱协议字段（rid/ts/wait），免得传输字段被当成智能体写的命令字段。"""
    op, me = r.get("op") or "send", dict(dl.task_sender(tk._me(), t), owner=False)
    body = outbox.payload(r)
    def scope_now():
        es = tk.members.effective_scope(tk._me(), t)
        return dict(es, actions=(es.get("actions") if es.get("restricted") else []) or [],
                    devices=(es.get("devices") if es.get("restricted") else []) or [])
    if op == "send":
        to = tk._to_ok(t, r.get("to", ""))
        note = tk._to_note(t) if to else ""   # 先算说明再投：算不出来这次请求就失败、不投，不会投了却没说明
        rp = r.get("reply")
        receipt = dl.submit(tk._me(), me, to if to is not None else r.get("to", ""), r.get("kind", ""), r.get("text", ""), None, None if rp is None else rp in (True, "是"),
                            {"via": "cli", **({"idem": "ob-" + r["rid"]} if r.get("rid") else {})})
        return receipt + (f"\n{note}" if note else "")
    if op == "reply":
        text = str(r.get("text") or "").strip()
        if not text: raise ValueError(T('要说的话是空的：从标准输入交，或写 --text'))
        to = tk._to_ok(t, "上级")
        note = tk._to_note(t) if to else ""
        receipt = dl.submit(tk._me(), me, to if to is not None else "上级", "完成", text, None, None,
                            {"via": "cli", "reply_op": True, **({"idem": "ob-" + r["rid"]} if r.get("rid") else {})})
        return receipt + (f"\n{note}" if note else "")
    if op == "agents":
        req = {k: v for k, v in body.items() if k != "op"}
        err = tk.ops.check(op, req)
        if err: raise ValueError(err)
        return tk.agents_wire(req)
    if op == "skillhub":
        req = {k: v for k, v in body.items() if k != "op"}
        err = tk.ops.check(op, req)
        if err: raise ValueError(err)
        return tk.skillhub.wire(tk._me(), req, {"write": False, "caller": me.get("ref") or "task"})
    if op in ("handback", "ask", "progress", "handover"):
        return tk.task_op(t, op, {k: v for k, v in body.items() if k != "op"})
    if op in tk.MEMBER_OPS:   # 5.0：成员的任务带着范围（沙箱里）经发件箱办 member、dispatch 这些：在服务进程里按任务记录认人
        if not tk.MEMBER_CMD: raise ValueError(T('服务这边没接这类命令'))
        svc_me = dict(me, outbox_envelope=outbox.transport(r))   # 信封只放在服务认定的身份对象里：命令正文没有它，dispatch 幂等仍取得到请求号
        rr = tk.MEMBER_CMD(svc_me, op, {k: v for k, v in body.items() if k != "op"})
        if rr.get("err"): raise ValueError(rr["err"])
        allow = (tk.ops.OPS.get(op, {}).get("out") or {})
        extra = {k: v for k, v in rr.items() if k in allow}
        if extra: r["_receipt"] = extra   # 服务回执里的机器字段（ref、changed）照原样写回箱里的回执
        return rr.get("wire") or rr.get("ok") or T('办成了')
    if op == "guard_denied":   # 护栏（scope_guard）记下这一轮被读边界拦下的路径：只记在任务记录上，交回卡住时 members.perm_auto_widen 照它判；凭据、实例边界类的拒绝护栏不记
        p = r.get("path")
        if not isinstance(p, str) or not os.path.isabs(p) or len(p) > 4096 or "\0" in p or "\n" in p: raise ValueError(T('路径不对'))
        rows = [x for x in (t.get("guard_denied") or []) if isinstance(x, dict) and x.get("path") != p]
        tk.update(t["id"], guard_denied=(rows + [{"path": p, "at": time.time()}])[-50:])
        return T('记下了')
    if op == "fetched":
        if not tk.inbox_fetch(t["id"], r.get("n")): raise ValueError(T('收件箱里没有这一条'))
        return T('记下了')
    if op == "act":
        acts = tk._mod("actions")
        sc = scope_now()
        if r.get("undo") is not None: ok, msg = acts.undo(tk._me(), r.get("undo") or "", me, sc.get("actions") or [])
        else: ok, msg = acts.request(tk._me(), r.get("name", ""), r.get("params") or {}, me, sc.get("actions") or [], member_approved=sc.get("member_actions") or [])
        if not ok: raise ValueError(msg)
        return msg
    if op == "lease":
        if t.get("status") != "running": raise ValueError(T('任务不在跑'))
        sc = scope_now()
        dev, allow = r.get("device", ""), set(sc.get("devices") or [])
        rc, msg = tk._mod("devices").take(t, dev, allow)
        if rc and dev not in allow and any(d.get("name") == dev for d in tk._mod("devices").config().get("devices") or []):
            msg = tk._mod("actions").scope_refusal(tk._me(), t, msg)   # 设备不在范围里：升级时冻结了旧范围的任务在这里说清为什么
        if rc: raise ValueError(msg)
        return T('租约给了')
    if op == "push_scan": return tk.push_scan_wire(r)   # 沙箱里的 pre-push 钩子：新提交的说明在箱里看不到名字文件，服务在箱外按同一份判法扫，回执是命中的 JSON（没命中是空表）
    if op == "mr_scan": return tk.mr_scan_wire(r)   # 沙箱里的 tasks.py mr：名字文件、配置里的主人真名在箱里被盖掉了，看不见不等于没有——服务在箱外按同一份判法扫，回执是拦下的原因（没命中是空串）
    raise ValueError(T('不认识的请求 {0}', op))


def _too_long_ack(tid, rid):
    """超长被丢的那一行：行首取得到请求号就回一条“太长”（ok 是假），箱里那边不用干等到超时；取不到就只记决策日志。上限不放宽（outbox.LINE_MAX）。"""
    if not rid: return
    tk._outbox_ack(tid, {"rid": rid, "op": ""}, False, T('这一行太长，服务没办：发件箱一行最多 {0}KB。把内容删短或分成几条再提交。', tk.outbox.LINE_MAX // 1024))

def _slow_outbox_row(r):
    """要在慢命令通道里办的发件箱行：动作可能几分钟；带 --grep 的分页读会把正则交给匹配子进程，也可能跑满时限；
    mr_scan、push_scan 在可见性缓存过期时要现查 gh repo view，走网络，不能占着服务的节拍。"""
    return r.get("op") in ("act", "merge", "mr_scan", "push_scan") or (r.get("op") == "grant" and str(r.get("do") or "") == "read" and r.get("file") and str(r.get("grep") or ""))


def outbox_drain(tid, slow=None, budget=None):
    """定时运行在沙箱里写不了状态：请求写进本任务的发件箱，服务在箱外校验、执行，把回执写进 outbox.ack.jsonl。
    一行坏的只记它自己，不影响别的行。slow：执行动作和慢正则可能要几分钟，bridge 传一个起线程的函数。
    没传 slow 的（runner 收尾）等放了锁再在原地跑：动作可能要几分钟，不能拿着锁让 bridge 干等。
    budget：这一批最多办几秒，没办完的留在发件箱里，下一次从没办的那行接着。返回处理了几行。"""
    d, n, stop, t0, later = tk.tdir(tid), 0, False, time.time(), []
    def offset():
        try:
            with open(os.path.join(d, "outbox.off")) as f: return int(f.read() or 0)
        except (OSError, ValueError): return 0
    try: size = os.lstat(os.path.join(d, "outbox.jsonl")).st_size
    except OSError: return 0
    if size == offset(): return 0   # 每一拍都来问：没有新行就不拿锁
    try:
        with tk._Lock(os.path.join(d, ".outbox.lock")):
            off = offset()
            rows, end = outbox.tail(os.path.join(d, "outbox.jsonl"), off)
            done = outbox.handled(d)   # 办过的、认领了还在跑的
            start = off   # 当前这一行在文件里的起点：超长被丢的那一行，从行首取请求号
            for line, pos in rows:
                if budget and n and time.time() - t0 > budget: break
                n += 1
                r = {}
                try:
                    r = outbox.parse(line)
                    rid, act = r.get("rid"), r.get("op") in ("act", "merge")
                    slowop = _slow_outbox_row(r)
                    if rid and rid in done: continue
                    if r.get("op") in ("reply", "send") and not dl.KEY:
                        stop = True
                        n -= 1
                        break
                    if slowop and not tk._acting(tid, 1): stop = True; break
                    if rid: done.add(rid)
                    if rid and act:
                        try: fsio.append(os.path.join(d, "outbox.claim"), rid + "\n")   # 先认领再跑：跑的时候服务重启了，重放也不跑第二次
                        except OSError: tk._acting(tid, -1); raise
                    if not slowop: tk._outbox_one(tid, r); continue
                    fn = lambda r=r: tk._outbox_bg(tid, r)
                    if not slow: later.append(fn); continue
                    try: slow(fn)
                    except RuntimeError as e:   # 线程起不来：没跑，计数还回去，回执说清楚
                        tk._acting(tid, -1); tk._outbox_ack(tid, r, False, T('没跑：服务起不了线程（{0}），过一会儿再提交一次', e))
                except ValueError as e:
                    tk.decide(T('发件箱坏行'), task=tid, why=str(e)[:200])
                    if line is None:
                        try: _too_long_ack(tid, outbox.head_rid(os.path.join(d, "outbox.jsonl"), start))
                        except OSError as e: tk.decide(T('发件箱坏行'), task=tid, why=T('超长的那一行读不了行首（{0}）', type(e).__name__))
                finally:
                    if not stop: fsio.write(os.path.join(d, "outbox.off"), str(pos))
                    start = pos
            if end != off and not rows: fsio.write(os.path.join(d, "outbox.off"), str(end))
    finally:
        for fn in later: fn()   # 锁放了再跑
    return n


def outbox_has_pending_reply(tid):
    """只读探测（不改 outbox.off 及任务状态；坏行记决策日志后跳过）：发件箱里有没有还没办的 reply 或 send 完成（只看不办）。"""
    d = tk.tdir(tid)
    off_p = os.path.join(d, "outbox.off")
    off = 0
    if os.path.isfile(off_p):
        with open(off_p) as f: raw = f.read().strip()
        off = int(raw) if raw.isdigit() else 0
    rows, _end = outbox.tail(os.path.join(d, "outbox.jsonl"), off)
    done = outbox.handled(d)
    for line, _pos in rows:
        try: r = outbox.parse(line)
        except ValueError as e: tk.decide(T('发件箱坏行'), task=tid, why=str(e)[:200])
        else:
            rid = r.get("rid")
            if rid and rid in done: continue
            if r.get("op") == "reply" or (r.get("op") == "send" and dl._canon_cat(r.get("kind") or "") == "完成"):
                return True
    return False


def _acting(tid, d):
    """正在跑的动作数加减一；加的时候到了上限就不加，返回 False。"""
    with tk.ACT_LOCK:
        k = tk.ACTING.get(tid, 0)
        if d > 0 and k >= tk.ACT_MAX: return False
        tk.ACTING[tid] = max(0, k + d)
        return True


def _outbox_bg(tid, r):
    try: tk._outbox_one(tid, r)
    finally: tk._acting(tid, -1)


def _outbox_one(tid, r):
    try: ok, msg = True, tk._outbox_do(tk.load(tid), r)
    except Exception as e: ok, msg = False, str(e)[:500] or type(e).__name__
    tk._outbox_ack(tid, r, ok, msg)


def _outbox_ack(tid, r, ok, msg):
    if not ok: tk.decide(T('发件箱没办'), task=tid, op=r.get("op"), why=msg)
    try: late = r.get("op") in ("act", "merge") and time.time() - float(r.get("ts") or time.time()) >= float(r.get("wait") or 60)
    except (TypeError, ValueError): late = False
    if late:   # #121：动作跑得比箱里等回执的时间长，箱里那边已经说“没等到”：结果另进收件箱，不丢
        try: tk.inbox_add(tid, "服务", False, tk.tr("merge.outbox_late", state=("merged" if ok else "failed"), msg=msg) if r.get("op") == "merge" else T('你之前提交的动作，当时没等到回执，现在办完了（{0}）：\n{1}', T('办成') if ok else T('没办成'), msg), kind="留言")
        except Exception: pass
    if r.get("rid"): fsio.append(os.path.join(tk.tdir(tid), "outbox.ack.jsonl"),
                                 json.dumps({"rid": r["rid"], "op": r.get("op"), "device": r.get("device"), "turn": (tk.load(tid) or {}).get("turn"),
                                             "ok": ok, "msg": msg, "ts": time.time(), **(r.get("_receipt") or {})}, ensure_ascii=False) + "\n")


def marks_drain(tid, t=None):
    """runner 从输出里解析出的 [投递]：按任务记录的身份投（bridge 进程里调，记录带签名）。返回投了几条。
    t 是调用方手里这份任务记录（巡检一轮里已经读好的），没给才现读。"""
    t = t if t is not None else tk.load(tid)
    try:
        if not t or os.lstat(os.path.join(tk.tdir(tid), "marks.jsonl")).st_size == (t.get("marks_off") or 0): return 0
    except OSError: return 0
    rows, _ = outbox.tail(os.path.join(tk.tdir(tid), "marks.jsonl"), t.get("marks_off") or 0)
    for line, pos in rows:
        try:
            r = outbox.parse(line)
            to = tk._to_ok(t, r.get("to", "")) if t.get("schedule") else None
            dl.submit(tk._me(), dl.task_sender(tk._me(), tk.load(tid)), to or r.get("to", ""), r.get("kind", ""), r.get("text", ""), None, r.get("reply"),
                      {"idem": f"mk{tid}-{pos}"})
        except ValueError as e: tk.event(tid, "progress", T('投递没送出：{0}', e))
        except Exception:
            cur = tk.load(tid)
            if isinstance(cur, dict): tk._index_put(tid, cur)   # 终态任务下一轮本来不再进遍历集合：投失败重新记账，下一拍接着重试；记账本身也失败就把这个错误交出去，不悄悄丢
            raise
        tk.update(tid, _touch=False, marks_off=pos)
    return len(rows)


def _freezer(t, on):
    if t.get("unit"):
        r = subprocess.run(["systemctl", "--user", "freeze" if on else "thaw", t["unit"]], capture_output=True, text=True)
        return r.returncode == 0, (r.stderr or r.stdout).strip()[-200:]
    try: os.killpg(t["pid"], signal.SIGSTOP if on else signal.SIGCONT); return True, ""
    except (OSError, TypeError) as e: return False, str(e)


def freeze_tick(now=None):
    """紧急冻结（方案 5.4）：可用内存低于冻结线或内存压力过冻结线，冻结优先级最低的单元（先定时运行，再最晚开的任务）；
    回到底线以上、压力回到压力线以下，按后冻先解解冻。一拍最多动一个，冻结和解冻都记理由。返回 [(冻结|解冻, 任务, 理由)]。"""
    now, rc, snap = now or time.time(), res.conf(tk.T), res.snapshot()
    ts = tk.live_tasks()   # 冻结只看在跑/未结束的任务；终态任务不参与内存决策
    for x in ts:   # 冻着的时候被取消、结束了，不再算冻着
        if x.get("frozen") and x["status"] != "running": tk.update(x["id"], _touch=False, frozen=None, frozen_why="")
    run_ = [x for x in ts if x["status"] == "running" and x.get("exec") != "cloud" and (x.get("unit") or x.get("pid"))]
    out = []
    for x in [x for x in run_ if x.get("frozen") and now - x["frozen"] > rc["freeze_max_min"] * 60]:   # 冻太久没缓过来：停掉，按中断交回
        m = int((now - x["frozen"]) // 60)
        why = T('内存紧，冻了 {0} 分钟还没缓过来（超过 {1} 分钟），停掉了', m, rc['freeze_max_min'])
        tk._freezer(x, False); tk.stop(x)
        tk.update(x["id"], _touch=False, frozen=None, frozen_why="", status="lost")
        tk.event(x["id"], "lost", why + T('。会话和工作树都在，内存宽松了再让它接着干。'))
        tk.decide(T('冻太久停掉'), task=tk.ref(x), why=why); out.append(("停掉", x, why))
    if out: return out
    hot, why = res.hot(snap, rc)
    if hot:
        cand = [x for x in run_ if not x.get("frozen")]
        if not cand: return []
        last = max([x for x in run_ if x.get("frozen")], key=lambda x: x["frozen"], default=None)
        if last and (now - last["frozen"] < rc["freeze_settle_s"] or snap["avail"] > (last.get("frozen_avail") or 0) + 0.1 * res.GB):
            return []   # 刚冻了一个：等内存信号反映出来（压力是 60 秒均值），没缓过来才冻下一个；在好转就不再冻
        t = min(cand, key=lambda x: (0 if x.get("schedule") else 1, -(x.get("launched") or 0)))
        why += T('；冻结') + (T('定时运行') if t.get("schedule") else T('最晚开的任务')) + T('，保住服务')
        ok, err = tk._freezer(t, True)
        if not ok:
            tk.decide(T('冻结失败'), task=tk.ref(t), why=f"{why}；{err}"); return []
        tk.update(t["id"], _touch=False, frozen=now, frozen_why=why, frozen_avail=snap["avail"])
        tk.decide("冻结", task=tk.ref(t), why=why)
        return [("冻结", t, why)]
    frozen = sorted([x for x in run_ if x.get("frozen")], key=lambda x: x["frozen"])
    if not frozen: return []
    cool, why = res.cool(snap, rc)
    t = frozen[-1]
    if not cool or now - t["frozen"] < rc["thaw_after_s"]: return []
    ok, err = tk._freezer(t, False)
    if not ok:
        tk.decide(T('解冻失败'), task=tk.ref(t), why=f"{why}；{err}"); return []
    why += T('，冻了 {0} 分钟', max(1, int((now - t['frozen']) // 60)))
    tk.update(t["id"], _touch=False, frozen=None, frozen_why="", thawed=now)
    tk.decide(T('解冻'), task=tk.ref(t), why=why)
    return [(T('解冻'), t, why)]


def unit_journal(t):
    if not t.get("unit"): return ""
    return subprocess.run(["journalctl", "--user", "-u", t["unit"], "-o", "cat", "-n", "40", "--no-pager"],
                          capture_output=True, text=True).stdout


def unit_result(t):
    """后台单元为什么结束：(systemd 的结果，如 oom-kill / exit-code / signal，内存峰值)。单元用 --collect 跑，结束后只能翻日志。
    OOMPolicy=continue 时只杀吃内存的那个进程，单元正常退出就没有 Failed 这行，不会误报。"""
    out = tk.unit_journal(t)
    if not out: return "", ""
    res = re.findall(r"Failed with result '([\w-]+)'", out)
    peak = re.findall(r"([\d.]+[KMGT]?) memory peak", out)
    return (res[-1] if res else ""), (peak[-1] if peak else "")


def lost_text(t):
    res, peak = tk.unit_result(t)
    if res == "oom-kill":
        return (T('后台进程没了：内存用光，被系统杀掉（内存峰值 {0}）。多半是任务里跑的测试或构建失控，接着干之前先查是哪条命令吃满了内存，别原样续跑。', peak or T('未知')))
    if res: return T('后台进程没了（systemd 结果：{0}', res) + (T('，内存峰值 {0}', peak) if peak else "") + "）"
    return T('后台进程没了（机器重启或被杀）')


def alive(t):
    if t.get("exec") == "cloud" and t.get("cloud"): return True   # 例程已建好，结果靠 cloud_poll 查分支，超时算中断
    if t.get("unit"):
        r = subprocess.run(["systemctl", "--user", "is-active", t["unit"]], capture_output=True, text=True)
        return r.stdout.strip() in ("active", "activating", "reloading")
    pid = t.get("pid")
    if not pid: return False
    try:   # 自己启动的子进程先回收，免得僵尸进程被当成活的
        if os.waitpid(pid, os.WNOHANG) != (0, 0): return False
    except ChildProcessError: pass
    try: os.kill(pid, 0); return True
    except OSError: return False


def stop(t):
    if t.get("unit"):
        subprocess.run(["systemctl", "--user", "stop", t["unit"]], capture_output=True)
    elif t.get("pid"):
        try: os.killpg(t["pid"], signal.SIGTERM); os.killpg(t["pid"], signal.SIGCONT)   # 冻着的进程组收到 SIGCONT 才处理 SIGTERM
        except OSError: pass
    tk.charge_killed(t["id"])


def charge_killed(tid):
    """被停掉的那一轮没有 result，CLI 不报花费：按 stream.log 里最后一个 result 之后的用量估一笔，免得取消的任务白花不记账。
    顾问的花费和没写完的输出不在里面，是下限。之后续接时 CLI 报的累计跟 cost 取大，不会重复算；累计里没含这一轮时会少记，不会多记。"""
    try:
        t = tk.load(tid) or {}
        msgs, seen = tk.stream_tail_usage(tid), t.get("killed_ids") or []
        usd, ids = 0.0, []
        for i, m in msgs.items():
            p = next((v for k, v in tk.KILL_PRICE.items() if k in (m.get("model") or "")), None)
            if not p or i in seen: continue
            u, ids = m["usage"], ids + [i]
            w5 = (u.get("cache_creation") or {}).get("ephemeral_5m_input_tokens") or 0
            w1 = max(0, (u.get("cache_creation_input_tokens") or 0) - w5)
            usd += ((u.get("input_tokens") or 0) * p[0] + (u.get("output_tokens") or 0) * p[1] + (u.get("cache_read_input_tokens") or 0) * p[2] + w1 * p[3] + w5 * p[4]) / 1e6
        if not usd: return
        tk.spend_add(tid, usd)
        tk.update(tid, _touch=False, cost=round((t.get("cost") or 0) + usd, 3), killed_ids=(seen + ids)[-400:])
    except FileNotFoundError: pass
    except Exception as e: tk.decide(T('没跑完的一轮没记账'), task=tid, why=f"{type(e).__name__}: {e}")


def tzfmt(fmt="%m-%d %H:%M", ts=None):
    """按实例时区格式化时间；服务器时区是 UTC 也不影响按天算的限额、给人看的时间。"""
    return tk.tz.strftime(fmt, tk.CFG, ts)


def bjtime(fmt="%m-%d %H:%M", ts=None):
    """旧名字；新代码用 tzfmt。"""
    return tk.tzfmt(fmt, ts)


def git(repo, *a): return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True)


def default_branch(repo, target=None):
    """仓库的主干分支名，所有地方都从这里取（#85：原来 4 处各写一遍，兜底都写死 main）。
    写了目标分支就用它；有远端读 origin/HEAD，再试 origin/main、origin/master；本地仓读主仓 HEAD 指向的分支，再读 init.defaultBranch。"""
    if target: return target
    if tk.git(repo, "remote").stdout.strip():
        r = tk.git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if r.returncode == 0 and r.stdout.strip(): return r.stdout.strip().split("/", 1)[-1]
        for n in ("main", "master"):
            if tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + n).returncode == 0: return n
    r = tk.git(repo, "symbolic-ref", "--short", "HEAD")
    if r.returncode == 0 and r.stdout.strip() and not r.stdout.strip().startswith("bot/"): return r.stdout.strip()
    return tk.git(repo, "config", "init.defaultBranch").stdout.strip() or "main"


def branch_ref(repo, name):
    """主干的引用：远端有就用远端的，没有用本地的。"""
    return ("refs/remotes/origin/" + name) if tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + name).returncode == 0 else "refs/heads/" + name


def content_merged(repo, tip, target_ref):
    """分支的改动是不是已经全在主干里：把分支合进主干，合出来的树跟主干一样就算合过（squash 合并、合并时分支落后于主干都认得出）。"""
    r = tk.git(repo, "merge-tree", "--write-tree", target_ref, tip)
    if r.returncode != 0: return False
    tree = (r.stdout.split() or [""])[0]
    return bool(tree) and tree == tk.git(repo, "rev-parse", target_ref + "^{tree}").stdout.strip()


def start_ref(repo, base_branch="", target="", fetch=True):
    """任务从哪切出来（#105）：写了开工基准就从它切（远端有用远端的，没推的本地分支也行）；没写就从合并目标切，没写目标用主干。
    写的分支找不到就报错，不悄悄改从主干切。返回 (起点, 出错说明)。"""
    remote = bool(tk.git(repo, "remote").stdout.strip())
    if remote and fetch: tk.git(repo, "fetch", "--quiet", "origin")
    has = lambda ref: tk.git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode == 0
    if base_branch:
        for ref in ((["origin/" + base_branch] if remote else []) + ["refs/heads/" + base_branch]):
            if has(ref): return ref, ""
        return "", T('开工基准分支 {0} 远端和本地都没有', base_branch)
    if not remote: return "HEAD", ""
    tg = tk.default_branch(repo, target)
    if has("origin/" + tg): return "origin/" + tg, ""
    if not target: return "HEAD", ""   # 什么都没写、远端也没有主干：照旧从当前 HEAD 切
    return "", T('目标分支 {0} 远端没有：写对分支名，或者用 --base 指定从哪个分支开工', tg)


def chat_bucket_of(t):
    """常驻成员对话轮的安全桶：系统来源/定时 sys；群聊 grp-<hash>（缺聊天号 fail-closed 空串）；
    主人私聊 owner-p2p；非主人私聊 p2p-<hash>（全缺标识 fail-closed 空串）。纯函数：不落盘、不记决策。"""
    if tk.is_system_origin(t) or (t or {}).get("schedule"): return "sys"
    orig = (t or {}).get("origin") or {}
    req = (t or {}).get("requester") or {}
    key = orig.get("key") or ""
    key_channel, ps = tk._key_parts(key)
    raw_ps = key.split(":") if key else []
    if len(raw_ps) > 2 and raw_ps[0] not in ("p2p", "grp") and raw_ps[1] in ("p2p", "grp") and (not ps or ps[0] not in ("p2p", "grp")):
        key_channel, ps = raw_ps[0], raw_ps[1:]   # 旧键用渠道名当前缀（如 wecom:grp:...）：按键里的 p2p/grp 分段归一
    key_type = {"p2p": "p2p", "grp": "group"}.get(ps[0] if ps else "", "")
    raw_ct = orig.get("chat_type")
    if raw_ct in ("p2p", "group"):
        ct = raw_ct
    elif raw_ct is not None:
        ct = key_type or "group"   # 空串或认不出的脏类型：照 origin_place 归成键里的类型，否则保守按群，不往宽处猜 p2p
    elif key_type:
        ct = key_type
    elif orig.get("chat_id"):
        home_cid = (tk.owner_home() or {}).get("chat_id") or ""
        ct = "p2p" if (home_cid and orig.get("chat_id") == home_cid) else "group"
    else:
        ct = ""
    ch = str(orig.get("channel") or (key_channel if key else "") or req.get("channel") or tk.DEFAULT_CHANNEL)
    if ct == "group":
        key_cid = ps[1] if len(ps) > 1 and ps[0] in ("p2p", "grp") else ""
        cid = orig.get("chat_id") or tk.origin_chat_id(orig) or key_cid
        return f"grp-{hashlib.sha256(f'{ch}:{cid}'.encode()).hexdigest()[:12]}" if cid else ""
    if tk.by_owner(t): return "owner-p2p"
    ini = (t or {}).get("initiator") or {}
    pid = next((x for x in (orig.get("sender_id"), req.get("id"), ini.get("id"), orig.get("chat_id")) if isinstance(x, str) and x), "")
    return f"p2p-{hashlib.sha256(f'{ch}:{pid}'.encode()).hexdigest()[:12]}" if pid else ""


def is_persistent_chat_worktree(t):
    """常驻成员对话轮的持久工作区：路径最后一段是 chat- 开头；老任务 TASK_ROOT/<tid> 原地兼容。"""
    return os.path.basename(str((t or {}).get("worktree") or "")).startswith("chat-")


def persistent_chat_worktree_path(repo, member_key, bucket):
    """按仓库、成员键、安全桶算持久对话工作区路径：TASK_ROOT 的深度=1 直接子目录。"""
    repo_real = os.path.realpath(tk.X(repo))
    repo_h8 = hashlib.sha256(repo_real.encode()).hexdigest()[:8]
    mem_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(member_key or "")).strip("_")[:16] or "m"
    mem_h6 = hashlib.sha256(str(member_key or "").encode()).hexdigest()[:6]
    return os.path.join(tk.TASK_ROOT, f"chat-{repo_h8}-{mem_slug}_{mem_h6}-{bucket}")


def persistent_chat_lock_path(wt):
    """持久对话工作区互斥锁：state/chat-worktrees/<工作区名>.lock，统一经 tk._Lock（flock）。"""
    return os.path.join(tk.STATE, "chat-worktrees", f"{os.path.basename(wt)}.lock")


def persistent_chat_agy_manifest(wt):
    """持久对话工作区的 agy 配置清单：state/chat-worktrees/<工作区名>.agy-agents.json。"""
    return os.path.join(tk.STATE, "chat-worktrees", f"{os.path.basename(wt)}.agy-agents.json")


def persistent_clone_box_task(t):
    """盘上是 clone 的常驻对话工作区用的任务副本：标记 _git_probe_sandbox，强制走最小探针 bwrap 沙箱
    （默认范围 Claude、未开工任务也不退回宿主机 git；不挂 Claude 凭据和实例状态）。不改原任务记录，不写盘。"""
    return dict(t, clone=True, _git_probe_sandbox=True)


def _unlink_quiet(path):
    if os.path.lexists(path): os.unlink(path)


def _chat_manifest_read(path):
    if not os.path.isfile(path) or os.path.islink(path): return {}
    try:
        with open(path, encoding="utf-8") as f: data = json.load(f)
    except (OSError, ValueError) as e:
        tk.decide(T('常驻对话工作区的 agy 配置清单读不了'), path=path, why=f"{type(e).__name__}: {e}")
        return {"_error": f"{type(e).__name__}: {e}"}
    return data if isinstance(data, dict) else {"_error": "not an object"}


def _chat_file_sha(path):
    if not os.path.isfile(path) or os.path.islink(path): return "not-file"
    try:
        with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        tk.decide(T('常驻对话工作区的 agy 配置文件读不了'), path=path, why=f"{type(e).__name__}: {e}")
        return "error:" + type(e).__name__


def _chat_git(clone, t, wt, *a):
    """持久工作区内的 git：盘上是 clone 时一律经 persistent_clone_box_task 在沙箱里跑（失败返回 None），非 clone 走宿主机 tk.git。"""
    return tk.clone_git(tk.persistent_clone_box_task(t), *a, result=True) if clone else tk.git(wt, *a)


def _chat_status_paths(raw):
    """git status --porcelain -z 的输出 → 全部改动/未跟踪路径，改名、复制的下一条原路径也收进来。"""
    out, rows, i = [], raw.split("\0"), 0
    while i < len(rows):
        row = rows[i]; i += 1
        if len(row) < 4: continue
        out.append(row[3:])
        if row[0] in "RC" or row[1] in "RC":
            if i < len(rows) and rows[i]: out.append(rows[i])
            i += 1
    return out


def make_worktree(t):
    """按 start_ref 定的起点切出任务分支；起点找不到就报错。持久对话工作区在锁内按安全桶复用，只在首次开工安全刷新 HEAD。"""
    wt, repo = t["worktree"], t["repo"]
    persistent = tk.is_persistent_chat_worktree(t)
    lock = tk._Lock(tk.persistent_chat_lock_path(wt)) if persistent else contextlib.nullcontext()
    with lock:
        if not persistent and os.path.isdir(wt): return t.get("base", "")
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        base, err = tk.start_ref(repo, t.get("base_branch") or "", t.get("target") or "")
        if err and t.get("moved"): base = t.get("base") or "HEAD"   # 换人接手从任务分支接着做，起点分支后来删了也不碍事
        elif err: raise RuntimeError(T('建工作树失败：') + err)
        target_sha, stash = "", ""
        if persistent:
            target_sha = tk.git(repo, "rev-parse", "--verify", "--quiet", base + "^{commit}").stdout.strip()
            if os.path.isdir(wt):
                disk_clone = os.path.isdir(os.path.join(wt, ".git"))
                need_clone = bool(t.get("schedule") or (t.get("scope") and not tk.default_scope(t)) or tk.agent_of(t).boxed)
                t_box = tk.persistent_clone_box_task(t) if disk_clone else t
                if disk_clone != need_clone:
                    st = _chat_git(disk_clone, t, wt, "status", "--porcelain", "-z")
                    paths = _chat_status_paths(st.stdout) if st is not None and st.returncode == 0 else None
                    clean = paths is not None and all(p == "_tmp" or p.startswith("_tmp/") for p in paths)
                    if clean:
                        wip_dir = os.path.join(wt, "_tmp")
                        if os.path.isdir(wip_dir):
                            stash = wt + f".tmp-stash-{os.getpid()}"
                            os.replace(wip_dir, stash)
                        if disk_clone:
                            removed = fsio.rmdir_tree_under(wt, tk.TASK_ROOT, "task clone")
                        else:
                            rr = tk.git(repo, "worktree", "remove", "--force", wt)
                            removed = rr.returncode == 0
                            if not removed:
                                removed = fsio.rmdir_tree_under(wt, tk.TASK_ROOT, "task clone")
                                tk.git(repo, "worktree", "prune")
                        if not removed:
                            if stash and os.path.isdir(stash): os.replace(stash, wip_dir)
                            raise RuntimeError(T('建工作树失败：') + T('旧的工作区删不掉'))
                        _unlink_quiet(tk.persistent_chat_agy_manifest(wt))
                    else:
                        new_wt = os.path.join(tk.TASK_ROOT, str(t["id"]))
                        t = tk.update(t["id"], _touch=False, worktree=new_wt)
                        tk.decide(T('常驻对话工作区形态不对且不干净，降级为独立工作区'), task=tk.ref(t), worktree=wt,
                                  why=T('形态不匹配，或有没提交的改动、沙箱不可用'))
                        persistent, wt = False, new_wt
                        if os.path.isdir(wt): return t.get("base", "")
                else:
                    final_sha = t.get("base_sha") or ""
                    if not t.get("session_started"):
                        box_bad = False
                        if disk_clone:
                            fr = tk.clone_git(t_box, "fetch", "--quiet", "--no-tags", repo, "+refs/remotes/origin/*:refs/remotes/origin/*", result=True)
                            if fr is None: box_bad = True
                        cur_r = _chat_git(disk_clone, t, wt, "rev-parse", "--verify", "HEAD")
                        st_r = _chat_git(disk_clone, t, wt, "status", "--porcelain", "--untracked-files=no")
                        cur_sha = cur_r.stdout.strip() if cur_r is not None and cur_r.returncode == 0 else ""
                        if box_bad or cur_r is None or st_r is None or cur_r.returncode != 0 or st_r.returncode != 0:
                            final_sha = cur_sha or final_sha
                            tk.decide(T('常驻对话工作区没刷新 HEAD：沙箱不可用或读不到状态'), task=tk.ref(t), worktree=wt)
                        elif st_r.stdout.strip():
                            final_sha = cur_sha or final_sha
                            tk.decide(T('常驻对话工作区没刷新 HEAD：有没提交的改动'), task=tk.ref(t), worktree=wt)
                        else:
                            final_sha = cur_sha or final_sha
                            if target_sha and cur_sha and cur_sha != target_sha:
                                mine = _chat_manifest_read(tk.persistent_chat_agy_manifest(wt))
                                bad = False
                                for rel in (".agents/hooks.json", ".agents/rules/yonty-bot.md"):
                                    val = mine.get(rel) if isinstance(mine, dict) else None
                                    if not isinstance(val, str) or val.startswith("symlink:"): continue
                                    p = os.path.join(wt, rel)
                                    if not os.path.isfile(p) or os.path.islink(p): continue
                                    if _chat_file_sha(p) != val: continue
                                    tr = _chat_git(disk_clone, t, wt, "ls-files", "--error-unmatch", rel)
                                    if tr is None: bad = True; break
                                    if tr.returncode != 0: os.unlink(p)
                                if not bad:
                                    co = _chat_git(disk_clone, t, wt, "checkout", "-q", "--detach", target_sha)
                                    if co is None:
                                        bad = True
                                    elif co.returncode == 0:
                                        final_sha = target_sha
                                        _unlink_quiet(tk.persistent_chat_agy_manifest(wt))
                                    else:
                                        tk.decide(T('常驻对话工作区没刷新 HEAD：checkout 没成'), task=tk.ref(t), worktree=wt)
                                if bad:
                                    tk.decide(T('常驻对话工作区没刷新 HEAD：沙箱不可用'), task=tk.ref(t), worktree=wt)
                    tk.update(t["id"], _touch=False, clone=disk_clone, base_sha=final_sha)
                    return base
        need_clone = bool(t.get("schedule") or (t.get("scope") and not tk.default_scope(t)) or tk.agent_of(t).boxed)   # 带范围的（定时运行、带权限的成员、别家 Agent）用独立 clone：沙箱里主仓库的 .git 是只读的；默认范围不算
        if need_clone:
            if t.get("moved"): base = t.get("base") or base   # 换人接手：从任务分支接着做，不从主干重来
            sha = tk.git(repo, "rev-parse", "--verify", "--quiet", ("refs/heads/" + t["branch"] if t.get("moved") else base) + "^{commit}").stdout.strip()
            clone_sha = target_sha if persistent else sha
            r = subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", repo, wt], capture_output=True, text=True)
            if r.returncode == 0:
                r = tk.git(wt, "checkout", "-q", "--detach", clone_sha) if persistent else tk.git(wt, "checkout", "-q", "-b", t["branch"], sha)
            if r.returncode != 0:
                fsio.rmdir_tree_under(wt, tk.TASK_ROOT, "half-built task clone")   # 建了一半的目录可能已经是仓库根：只删 TASK_ROOT 的下一级
                raise RuntimeError(worktree_failed(r.stderr))
            # 远端分支和地址照主仓库的样子摆好（这时里面还没跑过任何任务）
            tk.git(wt, "fetch", "-q", "--no-tags", repo, "+refs/remotes/origin/*:refs/remotes/origin/*")
            url = tk.git(repo, "remote", "get-url", "origin").stdout.strip()
            if url: tk.git(wt, "remote", "set-url", "origin", url)
            if persistent and stash and os.path.isdir(stash): os.replace(stash, os.path.join(wt, "_tmp"))
            tk.update(t["id"], _touch=False, clone=True, base_sha=clone_sha)
            return base
        if persistent: tk.git(repo, "worktree", "prune")   # 清掉指向已删除目录的失效登记，免得 add 报 missing but already registered worktree
        r = tk.git(repo, "worktree", "add", "--quiet", *(["--detach"] if persistent else ["-b", t["branch"]]), wt, base)
        if r.returncode != 0: raise RuntimeError(worktree_failed(r.stderr))
        if persistent:
            if not os.path.isdir(wt): raise RuntimeError(worktree_failed(r.stderr))
            if stash and os.path.isdir(stash): os.replace(stash, os.path.join(wt, "_tmp"))
            tk.update(t["id"], _touch=False, clone=False, base_sha=target_sha)
        return base


_LFS_MISSING = re.compile(r"git-lfs:\s*(?:command not found|not found|No such file)|command not found:\s*git-lfs|cannot run git-lfs|'lfs' is not a git command")


def worktree_failed(stderr):
    """建工作树失败时给主人的话。认得出是仓库用了 git-lfs、运行这台服务的机器上没装（git 起不了 git-lfs：shell 报 git-lfs: not found，
    或者 git 报 cannot run git-lfs、'lfs' is not a git command）就在前面补一句人话，原话留在后面；认不出照旧只给原话。
    认出的那种原话只留末尾 200 字：失败事件只带错误末尾 500 字（tasks_run._run），人话在前，不能被截掉。"""
    text = str(stderr or "")
    if not _LFS_MISSING.search(text): return T('建工作树失败：') + text.strip()[-300:]
    return T('建工作树失败：') + tk.tr("tasks.lfs_missing", raw=text.strip()[-200:])



# ---------- 任务取项目外仓库（#284）：服务在沙箱外用宿主机 git 取到工作树 _ext/<仓库名>/，落盘后整棵只读 ----------
_BRANCH_BAD = re.compile(r"(?:\.\.)|@\{|^refs/|[\x00-\x20~^:?*\[\\]")


def _valid_fetch_branch(b):
    """fetch --ref 和平台 API 回来的分支名先按 git ref 的安全子集核：分支名直接进 refspec，形状不对不办。"""
    b = str(b or "")
    if not b or len(b) > 200 or b.startswith(("-", "/")) or b.endswith(("/", ".")) or _BRANCH_BAD.search(b): return False
    return all(x and not x.startswith(".") and not x.endswith(".lock") for x in b.split("/"))


def _scrub_url_text(text):
    """错误和回执里不带 URL 用户info。git 报的地址一律先剥 user:token@ / user@。"""
    return re.sub(r"([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1", str(text or ""), flags=re.I)


def _fetch_addr(text):
    """成员写的地址 → 唯一一份规范写法，不是网络地址返回空串。只在这里解析一次：给主人看的、存进权限请求的、交给 git 的、算组织和来源的都用它，
    所以它既不能带密码，也不能丢连接参数。收 https://、ssh://、[用户@]主机:路径 三种：
    https 的用户名和密码都去掉（都可能是令牌）；ssh 和 scp 写法留用户名（git@ 是连接参数）、去密码；查询串和锚点去掉；host 小写，路径里的多余斜杠归一。
    剥完还有多余的 @ 或用户名不规矩，多半是手滑带了密码、分不清哪段是哪段：当场退回，退回的话里不带原文。"""
    text = str(text or "").strip()
    m = re.match(r"^(https|ssh)://(.*)$", text, re.I | re.S)
    if m:
        form, rest, user = m.group(1).lower(), m.group(2), ""
        u = re.match(r"^([^/@]*)@", rest)
        if u: user, rest = u.group(1).split(":", 1)[0] if form == "ssh" else "", rest[u.end():]
        if "@" in rest: raise ValueError(tk.tr("fetch.bad_target"))
        a = re.match(r"^(\[[0-9a-f:.]+\]|[^/:?#]+)(:\d+)?(/[^?#]*)", rest, re.I)
        if not a: raise ValueError(tk.tr("fetch.bad_target"))
        host, port, path = a.group(1).lower(), a.group(2) or "", a.group(3)
        if port[1:].lstrip("0") == {"https": "443", "ssh": "22"}[form]: port = ""   # 默认端口写不写是同一个地址
    else:
        a = re.match(r"^([^/@:]+):.*@([^/@:]+):([^@]+)$", text) or re.match(r"^(?:([^/@:]+)@)?([^/@:]+):([^@]+)$", text)   # 前一条是手滑写成 用户:密码@主机:路径 的，密码里有 / @ : 也算
        if "://" in text or not a:
            if re.match(r"^[^/]+:", text) and "@" in text: raise ValueError(tk.tr("fetch.bad_target"))
            return ""
        form, user, host, port, path = "scp", a.group(1) or "", a.group(2).lower(), "", a.group(3)
    path = re.sub(r"/{2,}", "/", path).rstrip("/")
    if not path or user and not re.fullmatch(r"[\w.+-]+", user): raise ValueError(tk.tr("fetch.bad_target"))
    who = user + "@" if user else ""
    return f"{who}{host}:{path}" if form == "scp" else f"{form}://{who}{host}{port}{path}"


def _finish_fetch_child(p, timeout):
    """git/gh 子进程的时限收尾：整组杀掉再收，子进程起的子孙不留。"""
    try: out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            p.communicate()
            raise ValueError(tk.tr("fetch.timeout"))
        except PermissionError as kill_error:
            p.communicate()
            raise ValueError(tk.tr("fetch.timeout")) from kill_error
        p.communicate()
        raise ValueError(tk.tr("fetch.timeout"))
    return subprocess.CompletedProcess(p.args, p.returncode, out, err)


_GIT_NOISY = re.compile(r"GIT_(?:TRACE\w*|CURL_VERBOSE|ASKPASS|CONFIG\w*)")   # GIT_CONFIG 一族全清：GLOBAL、SYSTEM、NOSYSTEM 这些也清，清完只放回本次注入的（GIT_CONFIG_COUNT 加每一对 KEY_n/VALUE_n）
_CRED = "Authorization: Basic "


def _auth_secrets(auth):
    """这一步带的令牌在原话里可能出现的两种样子：原文、请求头里的 base64。"""
    if not auth: return ()
    return tuple(x for x in (auth[2], base64.b64encode((auth[1] + ":" + auth[2]).encode()).decode("ascii")) if x)


def _proxy_secrets(proxy):
    """这一步带的按域代理（#389）在原话里可能出现的密码：代理地址原文、地址里写的（百分号编码的）密码、解码以后的密码。
    没带账号密码就只有地址原文；空串不算，不然原话里每个字都换成 ***。长的在前：先换整条地址，再换密码。
    地址是平台的 proxy_url 放行过的（方括号、端口都核过），这里再拆一次不会抛。"""
    if not proxy: return ()
    password = urllib.parse.urlsplit(proxy[1]).password
    out = [str(proxy[1] or "")]
    if password: out += [password, urllib.parse.unquote(password)]
    return tuple(x for x in dict.fromkeys(out) if x)


def _fetch_env(auth, proxy=None):
    """取仓库的子进程环境。不带令牌、不带代理时只有 GIT_TERMINAL_PROMPT=0、LC_ALL=C（报错按英文原文判，不随系统语言变），其余照服务自己的环境。
    带令牌或带代理（哪怕只有代理、没有令牌）时先清掉会把令牌或代理密码印出来、带进别的凭据和配置的变量（GIT_TRACE*、GIT_CURL_VERBOSE 会把请求头和
    代理连接写进日志；GIT_ASKPASS、GIT_CONFIG 一族），再把这次的几项经 GIT_CONFIG_COUNT 交给 git：令牌只到 http.<来源>/.extraHeader，
    代理只到 http.<来源>/.proxy，都不进参数、不进 .git/config，换别的来源的地址 git 不会带上它们。"""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    entries = []
    if auth: entries.append(("http." + auth[0] + "/.extraHeader", _CRED + _auth_secrets(auth)[1]))
    if proxy: entries.append(("http." + proxy[0] + "/.proxy", proxy[1]))
    if not entries: return env
    for k in [k for k in env if _GIT_NOISY.fullmatch(k)]: del env[k]
    env["GIT_CONFIG_COUNT"] = str(len(entries))
    for i, (key, value) in enumerate(entries):
        env["GIT_CONFIG_KEY_" + str(i)], env["GIT_CONFIG_VALUE_" + str(i)] = key, value
    return env


def _redact(text, auth=None, proxy=None):
    """git 原话脱敏：这一步带了令牌的，令牌原文和它的 base64 换成 ***；带了代理的，代理地址和它里面的密码（编码的、解码的）也一样换成 ***；
    最后剥地址里的 user:token@。先换后剥：密码里带斜杠或 `@` 的代理地址，先剥会剩下半截密码，整段换掉才干净。"""
    text = str(text or "")
    for secret in _auth_secrets(auth) + _proxy_secrets(proxy): text = text.replace(secret, "***")
    return _scrub_url_text(text)


def _fetch_task_project(t):
    """任务现在归属的项目短名：按项目归属表归并；问不出来退回任务记录里写的 project。"""
    return tk.members.container_of_task(tk._me(), t) if getattr(tk, "members", None) else (t.get("project") or "")


def _fetch_token(t, platform, spec=None):
    """取仓库/查合并请求分支的唯一令牌真源：经 psecrets.resolve_codeup_token 取项目令牌，没配才回退主机令牌。
    项目密钥坏了：决策日志记 fetch_secrets_broken（不带令牌值），转成 ValueError 拦下这次取仓库。返回 (值, 来源, 归属短名)。"""
    project = _fetch_task_project(t) or t.get("project") or ""
    try:
        return tk.psecrets.resolve_codeup_token(tk._me(), project, cfg=tk.CFG, platform=platform)
    except tk.psecrets.SecretStoreError as e:
        if spec is not None:
            tk.decide("fetch_secrets_broken", task=tk.ref(t), repo=spec.get("input", ""), why=str(e))
        raise ValueError(tk.tr("fetch.secrets_broken", why=str(e))) from e


def _fetch_auth(t, spec):
    """这次取仓库带不带平台令牌（#313）。批准范围已经判过、由 fetch_execute 调，这时才读令牌文件；
    带不带按整理过的 spec 判（不看成员写的原文）：平台登记了、开关开着、交给 git 的地址和平台声明的来源一字不差，
    再按项目优先、主机兜底的唯一真源取令牌，有值才带。返回 (来源, 用户名, 令牌)，其余是 None。
    带了就在决策日志里记一条来源（项目令牌写项目短名，主机令牌写主人本机），不记令牌和它的路径。"""
    platform = tk.platforms.get(spec.get("platform")) if tk.platforms and spec.get("platform") else None   # 平台名来自登记表自己，查不到就让它抛
    if not (platform and getattr(platform, "secret_name", "") and platform.enabled(tk.CFG) and platform.git_auth_accepts(spec)): return None
    token, source, project = _fetch_token(t, platform, spec)
    if source == "none" or not token: return None
    why = tk.tr("fetch.perm.project", project=project) if source == "project" else tk.tr("fetch.perm.host")
    tk.decide("fetch_host_token", task=tk.ref(t), repo=spec["input"], why=why)
    return (platform.git_origin, platform.git_user(tk.CFG), token)


def _fetch_proxy(spec):
    """这次取仓库走不走平台的按域代理（platforms.codeup.proxy，#389）。和带不带令牌同一个判法：平台登记了、开关开着、交给 git 的地址在平台声明的
    HTTPS 来源里一字不差（别的域名、仿冒站点、非默认端口、SSH/SCP 写法都不带），平台有 git_proxy（基类没有：别的平台照旧直连）才问它。
    配了代理地址返回 (来源, 代理地址)，没配返回 None。配置不合法时平台抛的 ValueError（只说 platforms.codeup.proxy 这个配置项，不回显地址和密码）
    直接上浮：克隆之前就报错，不起 git。"""
    platform = tk.platforms.get(spec.get("platform")) if tk.platforms and spec.get("platform") else None   # 平台名来自登记表自己，查不到就让它抛
    if not (platform and platform.enabled(tk.CFG) and platform.git_auth_accepts(spec) and hasattr(platform, "git_proxy")): return None
    proxy = platform.git_proxy(tk.CFG)
    return (platform.git_origin, proxy) if proxy else None


def _fetch_git(args, timeout=600, auth=None, proxy=None):
    """宿主机 git。起程序只认 agents._which_secure 解析出的绝对真实路径；GIT_NET_SAFE 留 GIT_SAFE 里挡仓库配置执行的几条，放开网络。
    auth=(来源, 用户名, 令牌) 只给走网络的 clone 和 fetch（#313）；proxy=(来源, 代理地址) 同样只给走网络的这几步（#389）：
    都经环境变量交给 git，见 _fetch_env。"""
    exe = tk.agents._which_secure("git")
    if not exe: raise ValueError(tk.tr("fetch.git_missing"))
    env = _fetch_env(auth, proxy)
    try:
        p = tk.agents._spawn_group([exe, *tk.GIT_NET_SAFE, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=env)
    except OSError as e:
        raise ValueError(tk.tr("fetch.git_missing")) from e
    return _finish_fetch_child(p, timeout)


def _fetch_gh_run(cmd, **kw):
    """GitHub 平台层要的进程执行器：它只拼 gh 形状的 argv，真正起进程在这里换成绝对路径。起不了、等超时都抛平台的原因错（MrLookupError），
    回执按原因说下一步。cwd 可选（默认实例根 tk.ROOT），合并通道按平台层要的工作目录传。"""
    exe = tk.agents._which_secure("gh")
    if not exe: raise tk.platforms.MrLookupError("no_tool")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        p = tk.agents._spawn_group([exe, *cmd[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=env, cwd=kw.get("cwd") or tk.ROOT)
    except OSError as e:
        raise tk.platforms.MrLookupError("no_tool") from e
    try: return _finish_fetch_child(p, 60)
    except ValueError as e:
        if str(e) == tk.tr("fetch.timeout"): raise tk.platforms.MrLookupError("timeout") from e
        raise


def _git_fetch_ok(args, what, timeout=600, plain=None, auth=None, proxy=None):
    """plain 是 (文案键, 参数)：这步没办成时不说通用的“git … 失败”，改说清意味着什么（哪个合并请求、哪条分支没了、下一步）；git 原话脱敏后接在最后。
    auth 是这一步带的令牌：原话里它的原文和 base64 也打码；proxy 是这一步带的代理：地址和它里面的密码（编码的、解码的）也打码。"""
    r = _fetch_git(args, timeout, auth, proxy)
    if r.returncode:
        raw = (r.stderr or r.stdout or "").strip()
        if ("redirection" in raw and "asked for:" in raw) or re.search(r"returned error: 30\d", raw): raise ValueError(tk.tr("fetch.not_repo"))   # 被带去登录页或别的网页：原文是一长串转义过的网址，看不出原因
        err = _redact(raw, auth, proxy)[-240:]
        if plain: raise ValueError(tk.tr(plain[0], **dict(plain[1], err=err or what)))
        raise ValueError(tk.tr("fetch.git_failed", what=what, err=err or what))


def _repo_path_text(url):
    """远端或本地写法里取路径部分，供推仓库名。只解析字符串，不访问它。"""
    text = str(url or "").strip()
    if "://" in text:
        try: return urllib.parse.urlsplit(text).path
        except ValueError as e: raise ValueError(tk.tr("fetch.bad_target")) from e
    m = re.match(r"^(?:[^/@\s]+@)?[^:/\s]+:(.+)$", text)
    if m: return m.group(1)
    return text


def _fetch_repo_name(url):
    path = _repo_path_text(url).rstrip("/")
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".git"): name = name[:-4]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", name) or name in (".", ".."): raise ValueError(tk.tr("fetch.bad_target"))
    return name


def _fetch_source_key(url):
    """fetch 自己认副本用的来源规范化形式：不看 clone 后的 remote.origin.url（它可能被改写），剥尾部斜杠和 .git，host 小写。"""
    text = str(url or "").strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    def path_key(path):
        path = path.strip("/")
        if path.lower().endswith(".git"): path = path[:-4]
        return path
    if "://" not in text:
        m = re.match(r"^(?:([^/@\s]+)@)?([^:/\s]+):(.+)$", text)
        if m: return "scp://" + (m.group(1) + "@" if m.group(1) else "") + m.group(2).lower() + "/" + path_key(m.group(3))
    try: u = urllib.parse.urlsplit(text)
    except ValueError: return text
    if u.scheme and u.netloc:
        return u.scheme.lower() + "://" + u.netloc.lower() + "/" + path_key(u.path)
    return path_key(text)


FETCH_MARK = ".yonty-fetch.json"   # 侧车文件放在 _ext/ 下：.<仓库名>.yonty-fetch.json；不进克隆出来的工作树，避免和上游同名文件冲突


def _fetch_marker_path(dest):
    return os.path.join(os.path.dirname(dest), "." + os.path.basename(dest) + FETCH_MARK)


def _fetch_spec_source_key(spec):
    """登记过的平台按平台、host、仓库路径归一：同一仓库换 https/ssh/scp 写法也是同一来源；没登记的按地址字面规范化。"""
    if spec.get("platform") and spec.get("host") and spec.get("path"):
        return spec["platform"] + "://" + str(spec["host"]).lower() + "/" + str(spec["path"]).strip("/")
    return "url:" + _fetch_source_key(spec.get("clone"))


def _fetch_write_marker(path, spec):
    """副本是 fetch 建的只认这个标记；任务能改副本内容，所以 remote.origin.url 不能当身份证明。先写在暂存目录，由 _fetch_swap 跟副本一起换进去。"""
    data = {"version": 1, "source": _fetch_spec_source_key(spec)}
    tk.fsio.write(path, json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _fetch_check_marker(dest, spec):
    try:
        with open(_fetch_marker_path(dest), encoding="utf-8") as f: got = json.load(f)
    except (OSError, ValueError):
        raise ValueError(tk.tr("fetch.dest_busy", name=spec["name"]))
    if got.get("version") != 1 or got.get("source") != _fetch_spec_source_key(spec):
        raise ValueError(tk.tr("fetch.dest_busy", name=spec["name"]))


def _fetch_project_repos(t):
    """本任务所属项目在 projects.json 登记的仓库清单。登记读不出来就把错误交出去，不悄悄按空清单继续判。"""
    proj = t.get("project") or tk.members.proj_of(tk._me(), t.get("repo") or "")
    entry = tk.members.pload(tk._me()).get(proj) or {}
    return tk.members.entry_repos(entry)


def _same_org_ref(a, b):
    """同一平台、同一 host、同一组织/命名空间。组织/命名空间取仓库路径去掉最后一层；GitHub 是 owner，Codeup 允许嵌套命名空间。"""
    if not a or not b or a.platform != b.platform or a.host.lower() != b.host.lower(): return False
    org = lambda x: x.path.rsplit("/", 1)[0].lower() if "/" in x.path else ""
    return bool(org(a)) and org(a) == org(b)


_SECRET_KV = re.compile(r'(?i)("?\w*(?:token|secret|password|authorization)\w*"?\s*[:=]\s*"?)([^"\s,}&]{8,})')   # 平台原话里回显的令牌类键值：值打码


def _mr_lookup_failed(url, platform, e, why=None, token_project=""):
    """平台查不到合并请求分支时的回执，三条路（同组织直取、总是允许当场取、批准后取）共用：哪个合并请求（地址是 _fetch_addr 脱过凭据的）、
    可能的原因、下一步怎么办；拿得到平台原话就脱敏后放最后。e 是平台抛的 MrLookupError（带原因码和原话）；别处的异常认不出原因，也不带它的原文。
    令牌文件路径不进来：平台层只给接口回的正文。token_project 非空且原因 auth：是项目自己的令牌坏了，不误报成主机账号没登录。
    代理这一层的原因（proxy_*，#389）是实例配置 platforms.codeup.proxy 出的错，平台根本没答话：原因和下一步都指向这个配置项，
    不改写成项目令牌坏了、账号没登录，也不带原话（回执里绝不出现“平台原话”）。"""
    got = e if isinstance(e, ValueError) and getattr(e, "why", "") in tk.platforms.LOOKUP_WHY else None   # 按原因码认，不按类身份：实例里的 platforms 可能是另一份加载
    label = platform.label if platform else ""
    why = why or (got.why if got else "unknown")
    detail = _SECRET_KV.sub(r"\1***", re.sub(r"\s+", " ", _scrub_url_text(got.detail if got else ""))).strip()[-240:]
    if why.startswith("proxy_"):
        reason, nxt, detail = tk.tr("fetch.mr_why_" + why, platform=label), tk.tr("fetch.mr_next_" + why, platform=label), ""
    elif why == "auth" and token_project:
        secret = getattr(platform, "secret_name", "") or "codeup_token"
        reason = tk.tr("fetch.mr_why_project_auth", project=token_project, platform=label)
        nxt = tk.tr("fetch.mr_next_project_auth", project=token_project, secret=secret)
    else:
        if why == "auth": why = "no_access"
        reason = tk.tr("fetch.gh_missing") if why == "no_tool" else tk.tr("fetch.mr_why_" + why, platform=label)   # 宿主机没有 gh 是服务自己起的程序，不是平台答的
        nxt = tk.tr("fetch.mr_next_" + why, platform=label)
    return tk.tr("fetch.mr_refs_failed", url=url, reason=reason, next=nxt,
                 detail=tk.tr("fetch.mr_detail", platform=label, detail=detail) if detail else "")


def fetch_spec(t, req, resolve=False):
    """把 fetch 请求整理成不带凭据的执行规格，返回 (spec, 是否同组织可直接办)。resolve=True 时才联网问 MR 分支（批准前不问）。
    平台答不了（含它漏出来的 SystemExit）都在这里变成说清原因和下一步的 ValueError：调用方只接 ValueError，漏出去就是“服务没回话”。"""
    raw = str((req or {}).get("repo") or "").strip()
    if not raw or len(raw) > 1000 or any(ch.isspace() or ord(ch) < 32 for ch in raw) or raw.startswith("-"):
        raise ValueError(tk.tr("fetch.bad_target"))
    clean = tk._fetch_addr(raw)
    if not clean: raise ValueError(tk.tr("fetch.local_relative" if tk.platforms and tk.platforms.is_local(raw) else "fetch.bad_target"))
    link = None
    # 写了非默认端口的不认作平台上的仓库：那头是不是同一个服务说不准，不借组织的授权，也不换成平台给的地址（主人批的和取的要是同一个）
    odd_port = bool(re.match(r"^(?:https|ssh)://[^/]*:\d+/", clean))
    if tk.platforms and not odd_port:
        for name in tk.platforms.PLATFORMS:
            link = tk.platforms.get(name).parse_mr_url(clean)
            if link: break
    branch = str((req or {}).get("ref") or "").strip()
    if branch and not _valid_fetch_branch(branch): raise ValueError(tk.tr("fetch.bad_ref"))
    mr = None
    if link:
        ref = link.repo
        clone = ref.clone_url
        mr = {"number": str(link.number), "platform": ref.platform, "url": clean}
    else:
        ref = tk.platforms.ref(clean) if tk.platforms and not odd_port else None
        # https 的已登记平台按平台给的地址取：授权认的是哪个仓库，取的就是哪个
        clone = ref.clone_url if ref and clean.startswith("https://") else clean
    if branch and mr: raise ValueError(tk.tr("fetch.bad_ref"))
    spec = {"task": int(t["id"]), "input": clean, "clone": clone, "ref": branch, "mr": mr,
            "platform": ref.platform if ref else "", "host": ref.host if ref else (tk.platforms.remote_host(clean) if tk.platforms else ""),
            "path": ref.path if ref else "", "name": _fetch_repo_name(clean if not mr else ref.path)}
    if mr and resolve:
        platform = tk.platforms.get(mr["platform"])
        token, token_project = None, ""
        if getattr(platform, "secret_name", ""):
            tok, source_name, resolved_proj = _fetch_token(t, platform, spec)
            if source_name == "project" and tok:
                token, token_project = tok, resolved_proj
        try:
            kw = {"token": token} if token else {}
            source, target = platform.mr_refs(link, run=tk._fetch_gh_run, cfg=tk.CFG, **kw)
        except (ValueError, KeyError, SystemExit) as e:
            raise ValueError(tk._mr_lookup_failed(mr["url"], platform, e, token_project=token_project)) from e
        if not (_valid_fetch_branch(source) and _valid_fetch_branch(target)) or (source == target and not _mr_number_ref(spec)):
            same = _valid_fetch_branch(source) and _valid_fetch_branch(target) and source == target   # 同名（fork 的 main 合到 main）只有按编号才分得开
            raise ValueError(tk._mr_lookup_failed(mr["url"], platform, None, "same_name" if same else "bad_reply"))
        mr["source"], mr["target"] = source, target
    direct = False
    if ref and tk.platforms:
        enabled = tk.platforms.get(ref.platform).enabled(tk.CFG)
        if enabled:
            direct = any(_same_org_ref(ref, tk.platforms.ref(repo)) for repo in _fetch_project_repos(t))
    return spec, direct


def fetch_direct(t, req):
    """同组织直接办的入口：这时才解析 MR 分支并落盘。"""
    spec, direct = tk.fetch_spec(t, req, resolve=False)
    if not direct: return spec, False, ""
    spec, _direct = tk.fetch_spec(t, req, resolve=True)
    return spec, True, tk.fetch_execute(t, spec)


def _fetch_org_key(spec):
    """组织范围的键：平台://host/仓库路径去掉最后一层，和 _same_org_ref 同一口径（host、路径都小写）。没登记的平台、路径只有一层的认不出组织，返回空串。"""
    platform, host, path = str(spec.get("platform") or ""), str(spec.get("host") or "").lower(), str(spec.get("path") or "")
    org = path.rsplit("/", 1)[0].lower() if "/" in path else ""
    return f"{platform}://{host}/{org}" if platform and host and org else ""


def fetch_perm_scope(t, spec):
    """取项目外仓库的“总是允许”绑在哪，返回 (主体, 键)：主体是这件任务所属的项目（按现在的归属算，项目改名、合并后跟着走），
    键是平台、host 和组织路径。认不出组织、任务没有项目、平台开关关着：主体是空串，这次只能批一次。"""
    project, key = tk.members.container_of_task(tk, t), _fetch_org_key(spec)
    platform = spec.get("platform") or ""
    on = bool(tk.platforms and platform and tk.platforms.get(platform).enabled(tk.CFG))
    return (tk._mod("perms").project_subject(tk, project) if project and key and on else ""), key


def fetch_perm_lines(t, spec, subject="", key=""):
    """请求正文。能“总是允许”的写清范围：哪个项目、哪个组织路径、只读；认不出组织的照旧只说批准后取只读副本。"""
    lines = [tk.tr("fetch.perm_repo", repo=spec["input"]), tk.tr("fetch.perm_task", ref=tk.ref(t), title=str(t.get("title") or "")[:80])]
    if subject: lines.append(tk.tr("fetch.perm_project", project=subject[len(tk._mod("perms").PROJECT):]))
    lines.append(tk.tr("fetch.perm_org", scope=key) if key else tk.tr("fetch.perm_scope"))
    if subject and key: lines.append(tk.tr("fetch.perm_always_scope", project=subject[len(tk._mod("perms").PROJECT):], scope=key))
    platform = tk.platforms.get(spec["platform"]) if tk.platforms and spec.get("platform") else None   # 平台名来自登记表自己，查不到就让它抛
    if platform and platform.enabled(tk.CFG) and platform.git_auth_accepts(spec):   # 只看地址（#313）：这里绝不打开令牌文件，有没有令牌到取的时候才知道
        lines.append(tk.tr("fetch.perm.ask"))
    return lines


def _chmod_fetch_tree(root, writable):
    """整棵副本去写权限/临时加回属主写权限。软链接本身不动。"""
    rows = [root]
    for cur, dirs, files in os.walk(root, followlinks=False):
        rows.extend(os.path.join(cur, x) for x in dirs + files)
    for path in rows:
        if os.path.islink(path): continue
        mode = stat.S_IMODE(os.lstat(path).st_mode)
        os.chmod(path, (mode | stat.S_IWUSR) if writable else (mode & ~0o222))


def _fetch_refspec(branch):
    return "+refs/heads/{0}:refs/remotes/origin/{0}".format(branch)


def _checkout_fetch_branch(dest, branch):
    _git_fetch_ok(["-C", dest, "checkout", "-q", "-B", branch, "refs/remotes/origin/" + branch], "checkout")


def _mr_number_ref(spec):
    """平台给的“按编号取合并请求代码”的远端引用（GitHub 的 refs/pull/<编号>/head、云效的 refs/changes/<编号>/head）：源分支删了、在别人 fork 里也取得到，
    取到的一定是这个合并请求那份。没登记平台、平台没有这种引用时是空串，调用方退回按源分支名取。"""
    platform = tk.platforms.get(spec["platform"]) if tk.platforms and spec.get("platform") else None   # 平台名来自登记表自己，查不到就让它抛
    return platform.review_ref(str(spec["mr"].get("number") or "")) if platform else ""


def _mr_alias(new, mr):
    """源和目标同名时合并请求代码落的本地分支名：mr-<编号>；新克隆里已经有同名的本地或远端分支就往后加序号，不盖别人的。"""
    base, n = "mr-" + str(mr.get("number") or ""), 0
    while True:
        name = base if not n else "{0}-{1}".format(base, n)
        taken = _fetch_git(["-C", new, "for-each-ref", "--count=1", "refs/heads/" + name, "refs/remotes/origin/" + name]).stdout.strip()
        if not taken: return name
        n += 1


def _mr_detail(spec):
    """合并请求副本的回执明细，直接取、“总是允许”当场取、主人批后取三处共用：源和目标不同名照旧给 diff 命令；
    同名时（fork 的 main 合到 main）合并请求的代码落在别名分支上（mr["alias"]，取的时候定的），写明是哪个。"""
    mr, path = spec.get("mr") or {}, "_ext/" + spec["name"]
    target, source, alias = mr.get("target") or "", mr.get("source") or "", mr.get("alias") or ""
    if alias: return tk.tr("fetch.diff_detail_same", path=path, name=source, target=target, source=alias)
    return tk.tr("fetch.diff_detail", path=path, target=target, source=source)


def _fetch_mr(new, spec, auth=None, proxy=None):
    """把合并请求的源和目标取进新克隆。auth 是这次带的令牌（#313）、proxy 是这次带的按域代理（#389），都只给两次走网络的 fetch。
    目标照旧按分支名取；源一律按平台给的编号引用取，落到副本里还叫源分支名（本地分支和 refs/remotes/origin/<源分支>），
    本仓库里同名的别的分支盖不过它。平台没有编号引用时退回按源分支名取。哪一步没取到都说清是哪个合并请求、哪条分支没了、下一步怎么办。"""
    mr, url = spec["mr"], spec.get("input") or ""
    target, source, number_ref = mr["target"], mr["source"], _mr_number_ref(spec)
    _git_fetch_ok(["-C", new, "fetch", "--quiet", "--no-tags", "origin", _fetch_refspec(target)], "fetch", auth=auth, proxy=proxy,
                  plain=("fetch.mr_target_failed", dict(url=url, target=target, ref="refs/heads/" + target)))
    local = source
    if number_ref and source == target: local = mr["alias"] = _mr_alias(new, mr)   # 本地的 for-each-ref：不走网络，不带代理
    refspec = "+" + number_ref + ":refs/remotes/origin/" + local if number_ref else _fetch_refspec(source)
    _git_fetch_ok(["-C", new, "fetch", "--quiet", "--no-tags", "origin", refspec], "fetch", auth=auth, proxy=proxy,
                  plain=("fetch.mr_source_failed", dict(url=url, source=source, ref=number_ref or "refs/heads/" + source)))
    _checkout_fetch_branch(new, target)
    _checkout_fetch_branch(new, local)
    return tk._mr_detail(spec)


def _fetch_update_existing(dest, spec):
    """已有副本只接受 fetch 标记里同一来源的 git 仓库；别名的目录不会被换掉。"""
    if os.path.islink(dest) or not os.path.isdir(dest) or not os.path.isdir(os.path.join(dest, ".git")):
        raise ValueError(tk.tr("fetch.dest_busy", name=spec["name"]))
    _fetch_check_marker(dest, spec)


def _fetch_stage_base(wt):
    """服务自己取仓库的地方，任务的工作树之外：平常是实例 state/fetch-stage；工作树在另一个文件系统时放工作树旁边，换进去才是一次改名。"""
    base = os.path.join(tk.ROOT, "state", "fetch-stage")
    os.makedirs(base, mode=0o700, exist_ok=True)
    if os.stat(base).st_dev != os.stat(wt).st_dev:
        base = os.path.join(os.path.dirname(wt), ".fetch-stage")
        os.makedirs(base, mode=0o700, exist_ok=True)
    if os.path.islink(base): raise ValueError(tk.tr("fetch.dest_busy", name=os.path.basename(base)))
    for name in os.listdir(base):   # 上次服务中途停了留下的
        old = os.path.join(base, name)
        if time.time() - os.lstat(old).st_mtime > 86400: _drop_fetch_stage(old, base)
    return os.path.realpath(base)


def _drop_fetch_stage(stage, base):
    """删暂存目录。删不净不许装没事，逐项原因交给调用方接在原始失败后面。"""
    problems = []
    if not os.path.lexists(stage): return problems
    try: _chmod_fetch_tree(stage, True)
    except OSError as e: problems.append("{0}: {1}".format(type(e).__name__, e)[:240])
    if not tk.fsio.rmdir_tree_under(stage, base, "external repo fetch stage"): problems.append(tk.tr("fetch.copy_left"))
    return problems


def _fetch_swap(wt, new, old, mark, name):
    """把取好的副本和它的标记换进 _ext/。_ext 和旧副本任务都改得到，所以只经目录句柄、不跟软链；旧的先挪进暂存目录，换不成再挪回来。"""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    wfd = os.open(wt, flags)
    try: efd = os.open("_ext", flags, dir_fd=wfd)
    finally: os.close(wfd)
    try:
        undo, kept = [], []   # undo：已经做了的挪动（暂存里的路径, _ext 里的名字, 是不是往里放）；kept：挪开的目录的（句柄, 原权限），还原时用
        try:
            for src, at, keep in ((mark, os.path.basename(_fetch_marker_path(name)), old + ".mark"), (new, name, old)):
                if at in os.listdir(efd):   # 占着位置的不管是什么都先挪开：标记的位置也可能被任务换成目录
                    st = os.stat(at, dir_fd=efd, follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        kept.append((os.open(at, flags, dir_fd=efd), stat.S_IMODE(st.st_mode)))
                        os.fchmod(kept[-1][0], 0o700)   # 换父目录要目录自己可写
                    os.rename(at, keep, src_dir_fd=efd)
                    undo.append((keep, at, False))
                os.rename(src, at, dst_dir_fd=efd)
                undo.append((src, at, True))
            nfd = os.open(name, flags, dir_fd=efd)
            try: os.fchmod(nfd, 0o555)
            finally: os.close(nfd)
        except OSError:
            for path, at, placed in reversed(undo):
                if placed: os.rename(at, path, src_dir_fd=efd)
                else: os.rename(path, at, dst_dir_fd=efd)
            for fd, mode in kept: os.fchmod(fd, mode)
            raise
        finally:
            for fd, _mode in kept: os.close(fd)
    finally: os.close(efd)


def fetch_execute(t, spec):
    """批准范围已经判过的执行部分：克隆到服务自己的暂存目录，整棵去写权限，再整份换进任务工作树 _ext/<仓库名>/。返回给任务看的回执。
    更新也重新克隆：旧副本任务改得动，它的 git 配置能改远端地址，还能让 git 执行命令，服务绝不在里面跑 git。取失败时旧副本原样留着。"""
    wt = os.path.realpath(t.get("worktree") or "")
    if not wt or not os.path.isdir(wt): raise ValueError(tk.tr("fetch.worktree_missing"))
    ext = os.path.join(wt, "_ext")
    if os.path.lexists(ext) and (os.path.islink(ext) or not os.path.isdir(ext)): raise ValueError(tk.tr("fetch.dest_busy", name="_ext"))
    os.makedirs(ext, exist_ok=True)
    dest = os.path.join(ext, spec["name"])   # 这条路径只用来核旧副本；克隆之后往 _ext 里放东西都经 _fetch_swap 的目录句柄
    if os.path.lexists(dest): _fetch_update_existing(dest, spec)
    proxy = _fetch_proxy(spec)   # 按域代理（#389）：配置不合法在建暂存目录、读令牌之前就报错
    base = _fetch_stage_base(wt)
    stage = tempfile.mkdtemp(prefix="fetch-", dir=base)
    new = os.path.join(stage, "new")
    auth = _fetch_auth(t, spec)   # 到这里授权已经判过：这时才读本机存的令牌。只给 clone 和合并请求的两次 fetch，本地的 for-each-ref、checkout 不带
    try:
        args = ["clone", "--quiet", "--no-tags"]
        if spec.get("mr") or spec.get("ref"): args.append("--no-checkout")
        if spec.get("ref"): args += ["--branch", spec["ref"]]
        _git_fetch_ok([*args, spec["clone"], new], "clone", auth=auth, proxy=proxy)
        detail = ""
        if spec.get("mr"): detail = _fetch_mr(new, spec, auth, proxy)
        elif spec.get("ref"):
            _checkout_fetch_branch(new, spec["ref"])
            detail = tk.tr("fetch.branch_detail", branch=spec["ref"])
        _chmod_fetch_tree(new, False)
        os.chmod(new, 0o700)   # 换父目录要目录自己可写，换进去以后再去掉
        _fetch_write_marker(os.path.join(stage, "mark"), spec)
        _fetch_swap(wt, new, os.path.join(stage, "old"), os.path.join(stage, "mark"), spec["name"])
    except Exception as e:
        problems = _drop_fetch_stage(stage, base)
        if problems: raise ValueError(tk.tr("fetch.cleanup_failed", cause=str(e), error="；".join(problems))) from e
        raise
    problems = _drop_fetch_stage(stage, base)
    if problems: tk.decide(tk.tr("fetch.copy_left"), task=tk.ref(t), why="；".join(problems))   # 副本已经换好，只是暂存没删净：一天后再取时接着删
    return tk.tr("fetch.done", path="_ext/" + spec["name"], detail=detail).strip()


def clone_git(t, *a, result=False):
    """在定时运行的工作树里跑 git：在沙箱里跑（读到的可能被改过，只当参考）。没有沙箱返回空；result=True 返回完整结果给服务看错误。"""
    box = tk.sandbox(t)
    if not box: return None if result else ""
    r = subprocess.run(box + ["git", "-C", t["worktree"], *a], capture_output=True, text=True, env=tk.run_env(t))
    return r if result else r.stdout


def clone_fetch(t):
    """定时运行的分支拉回主仓库。返回出错原因，成功（或没有工作树）返回空。"""
    if not t.get("clone") or not os.path.isdir(t.get("worktree") or ""): return ""
    box = tk.sandbox(t)
    if not box: return tk.box_why(t)
    b = t["branch"]
    r = subprocess.run(["git", *tk.GIT_SAFE, "-C", t["repo"], "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                        "--upload-pack", shlex.join(box + ["git", "upload-pack"]), t["worktree"], f"+refs/heads/{b}:refs/heads/{b}"],
                       capture_output=True, text=True, env=tk.run_env(t))
    return "" if r.returncode == 0 else r.stderr.strip()[-200:] or T('fetch 失败')
