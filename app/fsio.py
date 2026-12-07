#!/usr/bin/env python3
"""读写状态文件：不跟着预先摆好的软链接走。写是随机临时名加 O_EXCL|O_NOFOLLOW 再换上去；独占新建和读也带着 O_NOFOLLOW。

Input:  目标路径和内容
Output: write() 原子换掉目标文件（mode 是新文件的权限，默认跟 open 一样，只给本用户读写的传 0o600）；append() 往后加一行；bump() 只增不减的编号；opened() 打开来写（锁文件之类）；create() 独占新建一个文件，路径上已经有东西就报错、不覆盖；read() 读一个普通文件的内容，是软链接就报错；sha256_file() 给文件内容指纹。路径最后一段是软链接就报错
Pos:    tasks、delivery、scheduler、devices、actions、bridge、upgrade 和钩子写状态都走这里；按文件路径加载。
        实例状态的原子写只有这一个入口（要逐级确认父目录的用 wfpath.write_atomic）：自己拼临时名、自己 os.replace 的写法由 tests/test_state_atomic_ratchet.py 拦
"""
import errno, hashlib, json, os, secrets, stat


def write(path, text, mode=0o666):
    """写到同目录的随机临时名，再换上去。目标是软链接时换掉的是链接本身，不写它指的文件。调用方先建好上级目录。"""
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
    write(path, json.dumps(obj, ensure_ascii=False, indent=indent))


def create(path, data):
    """独占新建一个文件并写满：O_CREAT|O_EXCL|O_NOFOLLOW。路径上已经有东西（普通文件、软链接都算）就报 FileExistsError，不覆盖、不跟着写。
    写了一半出错，把自己刚建的那个没写完的删掉再报错，不留半截文件。"""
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
    with opened(path) as f: f.write(text)


def sha256_file(path):
    with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
