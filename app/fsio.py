#!/usr/bin/env python3
"""读写状态文件：不跟着预先摆好的软链接走。写是随机临时名加 O_EXCL|O_NOFOLLOW 再换上去；独占新建和读也带着 O_NOFOLLOW。

Input:  目标路径和内容
Output: write() 原子换掉目标文件（mode 是新文件的权限，默认跟 open 一样，只给本用户读写的传 0o600）；append() 往后加一行；bump() 只增不减的编号；opened() 打开来写（锁文件之类）；create() 独占新建一个文件，路径上已经有东西就报错、不覆盖；read() 读一个普通文件的内容，是软链接就报错；sha256_file() 给文件内容指纹。路径最后一段是软链接就报错
Pos:    tasks、delivery、scheduler、devices、actions、bridge、upgrade 和钩子写状态都走这里；按文件路径加载。
        实例状态的原子写只有这一个入口（要逐级确认父目录的用 wfpath.write_atomic）：自己拼临时名、自己 os.replace 的写法由 tests/test_state_atomic_ratchet.py 拦
"""
import errno, hashlib, importlib.util, json, os, secrets, stat, types

_MOD = []


def check_state(path, text, appended=False):
    """state/ 下的 json、jsonl 落盘前核成员引用字段（members.check_state，按“文件 → 字段表”查，容器里面递归）。
    这里是实例状态唯一的写入口（write、append、create 都先过它；wfpath.write_atomic 也调它），所以核在这一个口上：
    一个个保存函数去接总会漏。text 是要写的文字；write_json 直接给要写的对象，省得再解析一遍。
    不是 state/ 下的、不是 json 的照写；要写进 state 的 json、jsonl 内容不是 JSON 的拒写（核不了就不写，不照写一份坏的）。
    拒写抛 ValueError，盘上不变。
    appended：追加一行（jsonl）——这一行一定是新写的，不用读盘上原来那份（大文件逐行追加时不至于每行都读全文）。"""
    p = str(path).replace(os.sep, "/")
    if not p.endswith((".json", ".jsonl")) or "/state/" not in p and not p.startswith("state/"): return
    if not _MOD:
        src = os.path.join(os.path.dirname(os.path.realpath(__file__)), "members.py")   # members.py 不 import 这里，按路径加载
        spec = importlib.util.spec_from_file_location("yb_members_fsio", src)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); _MOD.append(mod)
    root = p[:p.find("/state/")] if "/state/" in p else "."
    tk = types.SimpleNamespace(ROOT=root)
    if isinstance(text, (str, bytes)):
        try:
            body = text.decode("utf-8") if isinstance(text, bytes) else text
            obj = [json.loads(x) for x in body.splitlines() if x.strip()] if p.endswith(".jsonl") else json.loads(body)
        except ValueError as e: raise ValueError(_MOD[0].state_not_json(tk, path, e)) from e
    else: obj = text
    _MOD[0].check_state(tk, path, obj, appended)


def write(path, text, mode=0o666, _checked=False):
    """写到同目录的随机临时名，再换上去。目标是软链接时换掉的是链接本身，不写它指的文件。调用方先建好上级目录。
    state/ 下的 json、jsonl 落盘前先过 check_state（write_json 已经核过的传 _checked）。"""
    if not _checked: check_state(path, text)
    tmp = f"{path}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def write_json(path, obj, indent=None):
    p = str(path).replace(os.sep, "/")
    if p.endswith((".json", ".jsonl")) and ("/state/" in p or p.startswith("state/")): check_state(path, obj)   # 直接给内容，不用再解析一遍
    write(path, json.dumps(obj, ensure_ascii=False, indent=indent), _checked=True)


def create(path, data):
    """独占新建一个文件并写满：O_CREAT|O_EXCL|O_NOFOLLOW。路径上已经有东西（普通文件、软链接都算）就报 FileExistsError，不覆盖、不跟着写。
    写了一半出错，把自己刚建的那个没写完的删掉再报错，不留半截文件。"""
    if isinstance(data, str): check_state(path, data)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666)
    try:
        with os.fdopen(fd, "wb") as f: f.write(data if isinstance(data, bytes) else str(data).encode("utf-8"))
    except BaseException:
        try: os.unlink(path)
        except OSError: pass
        raise


def read(path):
    """不跟软链接读一个普通文件的内容（字节）。路径最后一段是软链接，或者不是普通文件（目录、设备、管道），都报 OSError；管道不会把读取挂住。"""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode): raise OSError(errno.EINVAL, "not a regular file", path)
        with os.fdopen(fd, "rb", closefd=False) as f: return f.read()
    finally: os.close(fd)


def bump(path, key, seen=()):
    """只增不减的编号：取 max(计数文件里的, seen) + 1，先写盘再用。计数文件没了、坏了就从 seen 接着。调用方拿着锁。"""
    try:
        with open(path, encoding="utf-8") as f: st = json.load(f)
    except (OSError, ValueError): st = None
    st = st if isinstance(st, dict) else {}
    try: n = int(st.get(key) or 0)
    except (ValueError, TypeError): n = 0   # 只有这个键坏了：别的键照旧留着，不归零
    st[key] = 1 + max([n, *seen])
    write_json(path, st)
    return st[key]


def opened(path, flags=os.O_WRONLY | os.O_CREAT | os.O_APPEND, mode="a"):
    return os.fdopen(os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666), mode, encoding="utf-8")


def append(path, text):
    check_state(path, text, appended=True)
    with opened(path) as f: f.write(text)


def sha256_file(path):
    with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
