"""wfpath 拆出的间接命令扫描部件：切 shell token、切管道、判函数/进程替换/stdin shell，汇总 indirect_shell。

Input:  wf（门面全局名字代理）；命令文字和受保护目标
Output:  _ind_scan / _ind_pipelines / indirect_shell 等间接执行结构判定；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['_ind_read_paren', '_ind_read_tick', '_ind_scan', '_ind_pipelines', '_ind_seg_words', '_ind_seg_text', '_ind_has_function', '_ind_unresolved_head_fallback', '_ind_scan_indirect', 'indirect_shell']

def _ind_read_paren(s, start):
    """从 $( 之后的 start 起读到配对的 )；返回 (内部文字, 结束下标) 或 (None, start)。"""
    depth, q, i, n = 1, "", start, len(s)
    while i < n:
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n: i += 2; continue
            if c == q: q = ""
            i += 1; continue
        if c == "\\" and i + 1 < n: i += 2; continue
        if c in "'\"": q = c; i += 1; continue
        if c == "(": depth += 1; i += 1; continue
        if c == ")":
            depth -= 1
            if not depth: return s[start:i], i + 1
            i += 1; continue
        i += 1
    return None, start

def _ind_read_tick(s, start):
    """从反引号之后的 start 起读到结束反引号；返回 (内部文字, 结束下标) 或 (None, start)。"""
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n: i += 2; continue
        if c == "`": return s[start:i], i + 1
        i += 1
    return None, start

def _ind_scan(text):
    """把 shell 文字切成词/操作符（引号已去，$ 和反引号保留）并收出命令替换里的内层文字；切不开抛 ValueError。"""
    toks, subs, buf, started, i, n = [], [], [], False, 0, len(text)

    def flush():
        nonlocal buf, started
        if started or buf: toks.append(("w", "".join(buf)))
        buf, started = [], False

    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n:
                if text[i + 1] == "\n": i += 2; continue
                buf.append(text[i + 1]); started = True; i += 2; continue
            i += 1; continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0: raise ValueError("unclosed quote")
            buf.append(text[i + 1:j]); started = True; i = j + 1; continue
        if c == '"':
            i += 1; started = True
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    if text[i + 1] == "\n": i += 2; continue
                    if text[i + 1] in '\\"$`': buf.append(text[i + 1]); i += 2; continue
                    buf.append("\\"); i += 1; continue
                if text[i] == "$" and i + 1 < n and text[i + 1] == "(":
                    inner, j = wf._ind_read_paren(text, i + 2)
                    if inner is None: raise ValueError("unclosed substitution")
                    subs.append(inner); buf.append(text[i:j]); i = j; continue
                if text[i] == "`":
                    inner, j = wf._ind_read_tick(text, i + 1)
                    if inner is None: raise ValueError("unclosed backtick")
                    subs.append(inner); buf.append(text[i:j]); i = j; continue
                buf.append(text[i]); i += 1
            if i >= n: raise ValueError("unclosed quote")
            i += 1; continue
        if c == "`":
            inner, j = wf._ind_read_tick(text, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); buf.append(text[i:j]); started = True; i = j; continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            inner, j = wf._ind_read_paren(text, i + 2)
            if inner is None: raise ValueError("unclosed substitution")
            subs.append(inner); buf.append(text[i:j]); started = True; i = j; continue
        if c == "#" and not started:
            j = text.find("\n", i + 1)
            if j < 0: break
            i = j; continue
        if c in " \t\r":
            flush(); i += 1; continue
        if c in "{}" and (started or buf):
            buf.append(c); started = True; i += 1; continue   # 词中间的花括号是字面量（-I{}、${w}、{a,b}）
        if c == "{" and i + 1 < n and text[i + 1] == "}" and not (i and text[i - 1] == ")"):
            buf.append("{}"); started = True; i += 2; continue   # 独立占位符 {}；函数名后紧跟的 {} 留给 _ind_has_function
        op = next((x for x in wf._IND_OPS if text.startswith(x, i)), None)
        if op:
            if op in wf._IND_REDIRS and buf and all(ch.isdigit() for ch in "".join(buf)): buf, started = [], False
            flush(); toks.append(("o", op)); i += len(op); continue
        buf.append(c); started = True; i += 1
    flush()
    return toks, subs

def _ind_pipelines(toks):
    """按命令分隔符和管道切：返回 [[段, …], …]，每个元素是一条管道（段是 token 列表）。"""
    groups, group, seg = [], [], []

    def end_seg():
        nonlocal seg
        if seg: group.append(seg)
        seg = []

    def end_group():
        end_seg()
        if group: groups.append(list(group)); group.clear()

    for kind, val in toks:
        if kind == "o" and val in ("|", "|&"):
            end_seg(); continue
        if kind == "o" and val in wf._IND_CTRL:
            end_group(); continue
        seg.append((kind, val))
    end_group()
    return groups

def _ind_seg_words(seg):
    """一段命令的参数词（重定向符和目标不算参数）。"""
    words, skip = [], False
    for kind, val in seg:
        if kind == "o" and val in wf._IND_REDIRS:
            skip = True; continue
        if kind == "o": continue
        if skip: skip = False; continue
        words.append(val)
    return words

def _ind_seg_text(seg):
    """一段命令的全部词/操作符文字（含重定向目标），用来判上游段有没有提到受保护工具名。"""
    return " ".join(val for _kind, val in seg)

def _ind_has_function(toks):
    """有没有 shell 函数定义：name(){ … 或 function name（只在命令位置认，引号里的文字不是）。"""
    def at_cmd_start(i):
        if i == 0: return True
        kind, val = toks[i - 1]
        return kind == "o" and val in wf._IND_CTRL
    for i, (kind, val) in enumerate(toks):
        if kind != "w" or not at_cmd_start(i): continue
        if val == "function":
            if i + 1 < len(toks) and toks[i + 1][0] == "w" and wf._IND_IDENT.match(toks[i + 1][1]): return True
        if wf._IND_IDENT.match(val) and i + 3 < len(toks) and toks[i + 1] == ("o", "(") and toks[i + 2] == ("o", ")") and toks[i + 3] == ("o", "{"):
            return True
    return False

def _ind_unresolved_head_fallback(argv, seg_words):
    """xargs_only 下命令头仍是未展开变量/命令替换时：后面带 -I/-i/--replace 或目标含壳/解释器/替换串就失败关闭。"""
    if not argv: return False
    head = str(argv[0] or "")
    if not any(mark in head for mark in ("$", "`", "__YBCMDSUB__")): return False
    words = [str(x) for x in seg_words]
    args = words[1:]
    for a in args:
        if a in ("-I", "-i", "--replace") or a.startswith("-I") or a.startswith("-i") or a.startswith("--replace"):
            return True
        b = os.path.basename(a)
        if b in wf._IND_XARGS_SHELLS or wf._INL_INTERP.match(b): return True
        if "{}" in a or "__YBCMDSUB__" in a: return True
    return False

def _ind_scan_indirect(text, protected, depth, mode="all", skip_pipes=None, xargs_only=False):
    if depth > 8: return True
    toks, subs = wf._ind_scan(wf.decode_ansi_c_quotes(text))
    for inner in subs:
        if wf._ind_scan_indirect(inner, protected, depth + 1, mode, skip_pipes, xargs_only): return True
    if not xargs_only:
        if mode == "all" and wf._ind_has_function(toks): return True
        if mode in ("all", "proc") and wf._ind_proc_sub_shell(toks): return True
    env = {}
    for group in wf._ind_pipelines(toks):
        group_env = dict(env)
        for seg in group:
            words = wf._ind_seg_words(seg)
            wf._ind_apply_assignments(words, env)
            raw_argv = wf._ind_strip(words)
            argv = wf._ind_strip(words, env=env)
            if not xargs_only and mode in ("all", "head") and raw_argv and ("$" in raw_argv[0] or "`" in raw_argv[0]): return True
            if xargs_only and wf._ind_unresolved_head_fallback(argv, words): return True
            script = wf._ind_script(argv)
            if script is not None and wf._ind_scan_indirect(script, protected, depth + 1, mode, skip_pipes, xargs_only): return True
        if wf._ind_xargs_hits(group, protected, group_env, depth): return True
        if not xargs_only and mode == "all" and len(group) >= 2:
            upstream, segs = "", []
            for idx, seg in enumerate(group):
                if idx and wf._ind_reads_stdin_shell(wf._ind_strip(wf._ind_seg_words(seg))):
                    if skip_pipes is not None:
                        if not skip_pipes(segs): return True   # skip_pipes 只对能静态精确还原的纯字面量上游放行，由调用方按展开后的脚本再判；其余失败关闭
                    elif wf._ind_mentions(protected, upstream): return True
                upstream += " " + wf._ind_seg_text(seg)
                segs.append(wf._ind_seg_words(seg))
    return False

def indirect_shell(cmd, protected, mode="all", skip_pipes=None):
    """整条命令提到受保护工具名，且含受保护名称对应的间接执行结构时返回 True。
    mode="all" 判全部结构（变量命令头、shell 函数包装、管道喂给 shell、进程替换喂给 shell/source/.、xargs）；
    mode="head" 只判变量/命令替换命令头和 xargs；mode="proc" 只判进程替换喂给 shell/source/.（xargs 照判）。
    skip_pipes 是可选判断函数：收到管道上游各段的词列（list[list[str]]），返回 True 表示这段管道上游可由调用方精确展开后再判，不当间接执行一刀切；返回 False 照旧按间接执行拦下。
    protected 可以是正则/编译好的模式/判断函数；命令切不开（引号、替换没闭合）按命中处理（失败关闭）。"""
    text = wf.decode_ansi_c_quotes(cmd)
    has_protected = wf._ind_mentions(protected, text)
    # 拆词根拼装的 xargs 目标在原文/归一文本里可能没有连续受保护词根；归一后认到 xargs 就只走 xargs 语义扫描
    has_xargs = bool(re.search(r"\bxargs\b", wf.shell_probe_text(text)))
    if not has_protected and not has_xargs: return False
    try: return wf._ind_scan_indirect(text, protected, 0, mode, skip_pipes, xargs_only=not has_protected)
    except (ValueError, RecursionError): return True
