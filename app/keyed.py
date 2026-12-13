#!/usr/bin/env python3
"""同稳定键内容的代次（generation）登记。

Input:  实例根目录、对象类型、对象名、稳定键、perms.content_fp 算出的内容指纹
Output: state/keyed.json：每个键一条 {fp, generation, at}；代次只增不减，缺省按 0
Pos:    触发器、定时任务、webhook 盯事共用的小模块；只管代次，不管对象内容本身
"""
import fcntl
import importlib.util
import json
import os
import sys
import time

STATE = os.path.join("state", "keyed.json")


def _perms():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "perms.py")
    spec = importlib.util.spec_from_file_location("yb_perms_for_keyed_" + str(abs(hash(path))), path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _fsio():
    """同目录 fsio.py。状态写入口按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsio.py"))
    key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsio.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsio.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


_fsio = _fsio()   # state/keyed.json 只经它写：随机临时名、O_EXCL、再换上去
content_fp = _perms().content_fp   # 同一个函数对象：内容身份的算法只在 perms.py 里定义


def generation_of(obj):
    """读一条对象或请求上的代次；老状态没有这个字段，按 0。"""
    try: return int((obj or {}).get("generation") or 0)
    except (TypeError, ValueError): return 0


def request_generation(req):
    """读一条权限请求上的代次；老请求没有这个字段，按 0。"""
    try: return int((req or {}).get("gen") or 0)
    except (TypeError, ValueError): return 0


class file_lock:
    def __init__(self, path): self.path = path + ".lock"
    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self
    def __exit__(self, *a):
        fcntl.flock(self.fd, fcntl.LOCK_UN); os.close(self.fd)


def _path(root): return os.path.join(root, STATE)


def _load(root):
    try:
        with open(_path(root), encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): d = {}
    if not isinstance(d, dict): d = {}
    if not isinstance(d.get("keys"), dict): d["keys"] = {}
    return d


def _save(root, d):
    """keyed.json 里没有成员引用，所以不接 members.check_refs：键是 [类型, 编号, 稳定键]（编号是触发器、定时任务、盯着的工作的短名），
    值只有指纹、代次、时间。成员挂在哪个触发器上记在定时任务记录里，那份文件落盘前核。"""
    os.makedirs(os.path.dirname(_path(root)), exist_ok=True)
    _fsio.write_json(_path(root), d, 1)


def _kid(typ, source, key):
    return json.dumps([str(typ or ""), str(source or ""), str(key or "")], ensure_ascii=False, separators=(",", ":"))


def register(root, typ, source, key, fp, base=0, base_fp=None):
    """登记这次同键提交。指纹变了代次加一；没变不加。base_fp/base 是该键升级前或对象里已有的最新内容和代次。
    返回 {"generation", "changed", "fp"}。第一次出现的内容代次是 base（通常是 0）。"""
    if not key: return {"generation": 0, "changed": False, "fp": fp}
    try: base = int(base or 0)
    except (TypeError, ValueError): base = 0
    with file_lock(_path(root)):
        d = _load(root)
        kid = _kid(typ, source, key)
        cur = d["keys"].get(kid)
        had = isinstance(cur, dict) and isinstance(cur.get("fp"), str)
        if had:
            try: gen = int(cur.get("generation") or 0)
            except (TypeError, ValueError): gen = 0
            gen = max(gen, base)
            changed = cur.get("fp") != fp
            if changed: gen += 1
        else:
            changed = base_fp is not None and base_fp != fp
            gen = base + 1 if changed else base
        d["keys"][kid] = {"fp": fp, "generation": gen, "at": time.time()}
        _save(root, d)
    return {"generation": gen, "changed": changed, "fp": fp}


def current(root, typ, source, key, base=0):
    """这个键当前最新代次和指纹；没有登记过时按 base（通常 0）。"""
    try: base = int(base or 0)
    except (TypeError, ValueError): base = 0
    if not key: return {"generation": base, "fp": None}
    with file_lock(_path(root)):
        cur = _load(root)["keys"].get(_kid(typ, source, key))
    if not isinstance(cur, dict): return {"generation": base, "fp": None}
    try: gen = int(cur.get("generation") or 0)
    except (TypeError, ValueError): gen = 0
    return {"generation": max(gen, base), "fp": cur.get("fp")}
