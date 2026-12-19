#!/usr/bin/env python3
"""git / 仓库路径与子命令检查（白名单、危险选项、.git 元数据与 deny 规则匹配）。

Input:  git 词列/cwd/范围与 deny_extra
Output: 放行判定与匹配结果
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    'GIT_SUBCOMMANDS', 'GIT_SAFE_GLOBAL_FLAGS', 'GIT_FORBIDDEN_LONG', 'GIT_REBASE_FORBIDDEN_LONG',
    'GIT_CONFIG_READ_FLAGS', '_git_long_name', '_git_long_prefix_hit', '_git_forbidden_word',
    '_git_rebase_bad_word', '_git_subcommand_index', '_git_config_readonly', '_git_remote_readonly',
    '_git_expands_word', '_git_c_dirs_inside', '_git_effective_cwd', '_git_shell_var',
    '_git_word_inside', '_git_option_writes_inside', '_git_noindex_paths_inside', 'git_whitelist_ok',
    'shell_qualifier_miss', '_GIT_META_RE', 'path_has_git_component', '_git_message_word_indexes',
    'shell_touches_git_metadata', 'shell_rule_match', 'rule_spec_judgable', 'rule_match',
)

# Bash(git:*) 的白名单（secfix A）。名单本身同时写在文件头；改一边必须同步另一边。
GIT_SUBCOMMANDS = frozenset((
    "add", "am", "apply", "blame", "branch", "cat-file", "check-attr", "check-ignore", "check-ref-format",
    "cherry-pick", "checkout", "checkout-index", "clean", "commit", "commit-tree", "config", "count-objects",
    "describe", "diff", "diff-index", "diff-tree", "fetch", "format-patch", "fsck", "grep", "log",
    "ls-files", "ls-remote", "ls-tree", "merge", "merge-base", "merge-file", "merge-tree", "mv", "pull", "push",
    "range-diff", "read-tree", "rebase", "reflog", "remote", "reset", "restore", "rev-list", "rev-parse", "revert",
    "rm", "shortlog", "show", "show-ref", "stash", "status", "symbolic-ref", "tag", "update-index", "verify-commit",
    "verify-tag", "write-tree", "for-each-ref",
))
GIT_SAFE_GLOBAL_FLAGS = frozenset((
    "--no-pager", "--paginate", "-P", "--no-replace-objects", "--literal-pathspecs", "--glob-pathspecs",
    "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-advice",
))
# 危险长选项的一张表（不带前导 --；secfix A）：这些选项能换成外部程序、外部配置、gitdir/工作树或模板。
# git 的长选项认唯一前缀，所以判定不是精确比：--xxx（= 前的名字，长度≥2）是这里任何一个选项的前缀就拒（secfix4：
# --ex= 就是 --exec）；只写一个字母的“长选项”（push --e=、ls-remote --u=，真 git 2.56.1 上都起程序）没有正当写法，一律拒。
# 这张表和下面的几条只是防误操作：git 起外部程序的路子很多，靠看命令文字堵不全，安全边界是沙箱（docs/boundary.md）。
GIT_FORBIDDEN_LONG = frozenset((
    "upload-pack", "receive-pack", "exec", "exec-path", "open-files-in-pager", "template", "separate-git-dir",
    "config", "config-env", "extcmd", "git-dir", "work-tree", "namespace",
))
GIT_REBASE_FORBIDDEN_LONG = frozenset(("exec", "interactive"))
GIT_CONFIG_READ_FLAGS = frozenset(("--local", "--global", "--system", "--worktree", "--no-includes", "--includes", "--null", "-z", "--name-only", "--show-origin", "--show-scope"))

def _git_long_name(w):
    """一个长选项 = 前的名字（不带前导 --，小写）；不是长选项返回空串。"""
    s = str(w or "")
    if not s.startswith("--") or s == "--": return ""
    return s[2:].split("=", 1)[0].casefold()

def _git_long_prefix_hit(w, names):
    """这个长选项（或它的唯一缩写）是不是表里某项。git 认唯一前缀：缩写 2 个字母起按前缀比，只写 1 个字母的一律算命中。"""
    name = sg._git_long_name(w)
    return len(name) == 1 or (len(name) >= 2 and any(x.startswith(name) for x in names))

def _git_forbidden_word(w):
    """git 命令行里明确能换成外部程序、外部配置、gitdir/工作树或外部传输的写法。短横选项大小写敏感；长选项连同唯一缩写一起拒。
    短选项合并里带大写 O 的拒：git grep 的 -O[<pager>] 会开分页器，-nOtouch 这样的合并写法以前只认 -O 打头的。"""
    s = str(w)
    lw = s.casefold()
    if "ext::" in lw: return True
    if s.startswith("-c") and not s.startswith("--"): return True   # 全局 -c，也保守拒掉子命令的 -c 连用写法
    if s.startswith("-") and not s.startswith("--") and s != "-" and "O" in s[1:]: return True
    return sg._git_long_prefix_hit(s, sg.GIT_FORBIDDEN_LONG)

def _git_rebase_bad_word(w):
    """rebase 会交互或执行命令的写法：-x/--exec（含 -xcmd、--exec=cmd）和 -i/--interactive。长选项缩写和危险表同一个判法；
    短选项可以连写，遇到第一个带值的选项（-C/-S/-r/-s/-X）后余下的是它的值，不再按选项字母看。"""
    s = str(w or "")
    if s.startswith("-") and not s.startswith("--") and s != "-":
        for ch in s[1:]:
            if ch in ("i", "x"): return True
            if ch in ("C", "S", "r", "s", "X"): break
    return sg._git_long_prefix_hit(s, sg.GIT_REBASE_FORBIDDEN_LONG)

def _git_subcommand_index(words):
    """git 全局安全选项后的子命令下标。只认少数无值选项和 -C <目录>；--git-dir/--work-tree/-c/别的写法一概不认。"""
    i = 1
    while i < len(words):
        w = words[i]
        if w == "-C":
            if i + 1 >= len(words): return None
            i += 2
        elif w in sg.GIT_SAFE_GLOBAL_FLAGS:
            i += 1
        elif w.startswith("-"):
            return None
        else:
            break
    return i if i < len(words) else None

def _git_config_readonly(args):
    """git config 只放查询：--get 键 [值模式]，--list/-l。写操作、--file/--blob/--add/--unset 和所有没点名的选项都不放。"""
    mode, positional = "", []
    for w in args:
        if w in ("--get", "--list", "-l"):
            if mode: return False
            mode = w
        elif w in sg.GIT_CONFIG_READ_FLAGS:
            continue
        elif w.startswith("-"):
            return False
        else:
            positional.append(w)
    if mode == "--get": return len(positional) in (1, 2)
    if mode in ("--list", "-l"): return not positional
    return False

def _git_remote_readonly(args):
    """git remote 只放只读形态：裸 remote、-v/--verbose、show [-n] <名>、get-url <名>。"""
    if not args or args in (["-v"], ["--verbose"]): return True
    op = args[0]
    if op == "get-url": return len(args) == 2 and not args[1].startswith("-")
    if op != "show": return False
    positional = []
    for w in args[1:]:
        if w == "-n": continue
        if w.startswith("-"): return False
        positional.append(w)
    return bool(positional)

def _git_expands_word(word, flags):
    """git 的这个参数 shell 还会展开：没加引号的 * ? [ （通配符，.g* 就拼得出 .git/，词里却没有 .git 字样）。
    引号里、反斜杠转义来的字符按文字算（flags 是 simple_shell_words 交的逐字符标记）。花括号展开不用在这里管：
    花括号本身就不是一条简单命令，前面已经拒了。"""
    return any(f != "q" and ch in "*?[" for ch, f in zip(str(word or ""), flags or ""))

def _git_c_dirs_inside(words, cwd):
    """git -C 的每个目录都落在本任务工作树（这次调用的 cwd）里：按 git 的做法一个个换过去再解析，软链和 .. 解开以后比。
    没给 cwd 算不在；路径解不开（家目录都定不了的 ~）让错照常抛出去，交给失败关闭外壳整条拦。"""
    if not cwd: return False
    root = sg._real(cwd)
    cur = root
    for i, w in enumerate(words):
        if w != "-C": continue
        if i + 1 >= len(words): return False
        cur = sg._real(os.path.join(cur, os.path.expanduser(words[i + 1])))
        if not sg.under(cur, root): return False
    return True

def _git_effective_cwd(words, cwd):
    """git 全局 -C 依次换过去的落点。白名单已经核过每个 -C 都在本任务工作树里，这里只算相对路径该按哪个目录解。"""
    root = sg._real(cwd or "")
    cur, i = root, 1
    while i < len(words):
        w = words[i]
        if w == "-C" and i + 1 < len(words):
            cur = sg._real(os.path.join(cur, os.path.expanduser(words[i + 1]))); i += 2; continue
        if w in sg.GIT_SAFE_GLOBAL_FLAGS: i += 1; continue
        break
    return cur

def _git_shell_var(s):
    return bool(re.search(r"\$(?:[A-Za-z_][\w]*|\{[^}]+\})", str(s or "")))

def _git_word_inside(w, root):
    """一个要写/读文件的路径参数解开以后是不是落在 root 里。- 是 stdin/stdout；变量展开算不出，按外面拒。"""
    s = str(w or "")
    if not s or s == "-": return True
    if sg._git_shell_var(s): return False
    p = os.path.expanduser(s)
    if not os.path.isabs(p): p = os.path.join(root, p)
    return sg.under(sg._real(p), root)

def _git_option_writes_inside(args, root, names):
    """--output=/--prefix= 这类写文件的选项落点在工作树里。等号和分开写两种都认；没写值、变量展开按越界拒。"""
    for i, w in enumerate(args):
        val = None
        for name in names:
            if w.startswith(name + "="): val = w.split("=", 1)[1]
            elif w == name and i + 1 < len(args): val = args[i + 1]
        if val is not None and not sg._git_word_inside(val, root): return False
    return True

def _git_noindex_paths_inside(args, root):
    """git grep/diff --no-index 的位置参数都在工作树里。第一个词多半是搜索词：按普通相对路径解也在树里，不误拦；
    选项的分离值一并按路径核（-f/--file 这种本来就会读文件），看不懂的变量按越界拒。"""
    if "--no-index" not in args: return True
    for w in args:
        if w in ("--", "--no-index"): continue
        if w.startswith("--"):
            if "=" in w:
                v = w.split("=", 1)[1]
                if (sg._git_shell_var(v) or v.startswith(("/", "~", ".", ".."))) and not sg._git_word_inside(v, root): return False
            continue
        if w.startswith("-") and w != "-": continue
        if not sg._git_word_inside(w, root): return False
    return True

def git_whitelist_ok(words, quoted=None, cwd=None):
    """一条简单命令是不是白名单内的 git。第一个词必须正好是 git；未知子命令、仓库别名和所有 git 自带但没点名的子命令都拒。
    参数里没加引号的通配符拒；-C 只许指向本任务工作树里（要给 cwd）。"""
    if len(words) < 2 or words[0] != "git" or any(sg._git_forbidden_word(w) for w in words): return False
    if any(sg._git_expands_word(w, q) for w, q in zip(words, quoted or [])): return False
    if words[1:] == ["-h"]: return True   # git 自己的短用法：只读，不开分页器
    idx = sg._git_subcommand_index(words)
    if idx is None or not sg._git_c_dirs_inside(words, cwd): return False
    sub, args = words[idx], words[idx + 1:]
    if sub not in sg.GIT_SUBCOMMANDS: return False
    if sub == "config": return sg._git_config_readonly(args)
    if sub == "remote": return sg._git_remote_readonly(args)
    if sub == "rebase" and any(sg._git_rebase_bad_word(w) for w in args): return False
    gcwd = sg._git_effective_cwd(words, cwd)
    if sub in ("grep", "diff") and not sg._git_noindex_paths_inside(args, gcwd): return False
    if not sg._git_option_writes_inside(args, gcwd, ("--output",)): return False
    if sub == "checkout-index" and not sg._git_option_writes_inside(args, gcwd, ("--prefix",)): return False
    return True

def shell_qualifier_miss(sc, cmd, raw=None, cwd=None):
    """范围-工具只给了带限定的 shell（Bash(git:*)，没有不带限定的 Bash）时，返回 (第一个不匹配的词, 切不开的原因)；匹配两个都空。
    名单里有整个 Bash、或者没有限定时不用核。限定里判不了的写法（空限定、通配）不猜；命令不是一条简单命令也不猜：整条不放（第一个返回 ?）。
    cmd 是剥掉 heredoc 正文后的（wfpath.cut_heredocs，和别的护栏同一份）；剥不动（没有结束标记、bash 会展开、多行引号）按判不清整条不放。"""
    pc = sg._pc()
    state = pc.shell_scope_rules(sc.get("tools")) if pc else {"whole": False, "qualified": []}
    if state["whole"] or not state["qualified"]: return "", ""
    if raw is not None and raw == cmd and re.search(r"<<-?[\'\"]?[A-Za-z_]", raw): return "?", "heredoc"
    rules = [(spec, sg._spec_parts(spec)) for spec in state["qualified"]]
    judgeable = [(spec, parts) for spec, parts in rules if parts]
    if not judgeable: return "?", ""
    quoted = []
    words, lex_error = sg.simple_shell_words(cmd, heredoc_tail=raw is not None and raw != cmd, quoted=quoted)
    if words is None: return "?", lex_error
    for spec, parts in judgeable:
        prefix = spec.endswith(":*")
        if not (words[0] == parts[0] and words[1:len(parts)] == parts[1:] and (prefix or len(words) == len(parts))): continue
        # 第一个词是 git 的前缀限定都还得过白名单（升级前档案里可能留着 Bash(git :*) 这种写法，它按前缀等于整个 git）
        if parts[0] == "git" and prefix and not sg.git_whitelist_ok(words, quoted=quoted, cwd=cwd): continue
        return "", ""
    return words[0], ""

# .git 元数据边界（secfix A）：带范围成员不能用结构化写工具或 Bash 命令行直接碰任何 .git 目录/文件本体和下面内容。
_GIT_META_RE = re.compile(r'''(?:^|[\s/\\"'`=:,(){}<>])\.git(?:/|$|[\s"'`),;\\])''')

def path_has_git_component(path):
    """路径里有没有正好叫 .git 的一级（realpath 后判；.gitignore/.gitattributes 不算）。"""
    parts = os.path.normpath(str(path or "")).split(os.sep)
    return ".git" in parts

def _git_message_word_indexes(words):
    """git commit/tag/merge/stash 的 -m/--message 参数是提交说明文字，不是路径；里面的 .git 字样不算碰元数据。"""
    if not words or words[0] != "git": return set()
    idx = sg._git_subcommand_index(words)
    if idx is None or words[idx] not in ("commit", "tag", "merge", "stash"): return set()
    skip = set()
    for i, w in enumerate(words):
        if w in ("-m", "--message") and i + 1 < len(words): skip.add(i + 1)
        elif w.startswith("--message=") or (w.startswith("-m") and len(w) > 2): skip.add(i)
    return skip

def shell_touches_git_metadata(cmd, depth=0):
    """shell 命令拆开后的词里有没有指向 .git 的路径/片段。提交说明是文字；命令替换、sh -c/eval 里的命令递归拆。
    词法拆不开但文字里看着像，按碰到处理（失败关闭）。"""
    try: segments = sg.shell_word_segments(str(cmd or ""), depth)
    except ValueError: return bool(sg._GIT_META_RE.search(str(cmd or "")))
    for words in segments:
        skip = sg._git_message_word_indexes(words)
        if any(sg._GIT_META_RE.search(w) for i, w in enumerate(words) if i not in skip): return True
    return False

def shell_rule_match(spec, cmd):
    """shell 规则逐段判：复合命令里任何一段命中都算命中；切不开按命中处理（拒绝规则失败关闭）。"""
    import fnmatch
    try: segments = sg.shell_segments(cmd)
    except ValueError: return True   # 切不开时 shell 拒绝规则按命中处理：失败关闭
    if spec.endswith(":*"):
        prefix = spec[:-2]
        return any(x.startswith(prefix) for x in segments)
    if "*" in spec: return any(fnmatch.fnmatchcase(x, spec) for x in segments)
    return any(x == spec for x in segments)

def rule_spec_judgable(cap, spec):
    """这条带参数的规则能不能在中立事件上判。路径类能力的 fnmatch 和 shell 前缀能判；domain 这类没有中立目标语义的规则判不了。"""
    if not spec: return True
    if cap == "shell.exec": return True
    return cap in sg.PATH_RULE_CAPS

def rule_match(rule, cap, ti, cwd, strict_shell=False):
    """Narrow Claude-settings rule matcher used for instance deny_extra: Tool or Tool(spec). Path specs use fnmatch; non-Claude shell prefixes apply to every shell word."""
    pc = sg._pc()
    if not pc: return False
    rcaps, spec = pc.permission_rule_caps(rule)
    if cap not in rcaps: return False
    if not spec: return True
    import fnmatch
    if cap == "shell.exec":
        if not strict_shell: return False   # Claude 的 Bash 规则由原生 permissions 判，钩子层保持主干行为
        cmd = str((ti or {}).get("command") or (ti or {}).get("CommandLine") or "")
        return sg.strict_shell_rule_match(spec, cmd)
    paths = sg.event_paths(ti or {}, cwd)
    expanded = os.path.expanduser(spec)
    if expanded.startswith("//"): expanded = expanded[1:]
    variants = {expanded, sg._real(expanded)}
    if expanded.endswith(os.sep + "**"):
        variants.add(expanded[:-3].rstrip(os.sep) or os.sep)
        variants.add(sg._real(expanded[:-3].rstrip(os.sep) or os.sep))
    return any(fnmatch.fnmatchcase(p, x) or p == x for p in paths for x in variants)
