"""把全量测试切成几片，分给 CI 的 GitHub 机器并行跑。

Input: tests/ 下所有 test_*.py、scripts/ci/test-durations.txt（测试文件历史耗时：模块、秒、当时的条数）。
Output: `check` 核对分法；`matrix` 给 GitHub Actions 输出片号；`count` 输出固定片数；`run <片号> [片数]` 先核对，再按文件跑这一片，打印耗时、跳过的和条数。
    核对不过、有测试没过、有测试被跳过、跑到的编号和该跑的对不上，退出码都是 1。
Pos: .github/workflows/ci.yml 的测试 matrix 作业用它。分法按文件历史耗时贪心装箱；同一份代码每次分法一样。
"""
import collections
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DURATIONS = os.path.join(ROOT, "scripts", "ci", "test-durations.txt")
SHARD_COUNT = 14   # 片数。matrix 也由这里出，改这一个数就换片数
SHARD_LIMIT = 150   # 每片预估秒数上限；单个文件自己超过时例外，只列出来
FILE_LIMIT = 900   # 单个测试文件的秒数上限
TEST_PATTERN = "test_*.py"
ENV = dict(os.environ)   # 枚举要导入全部测试文件，它们改的环境变量不带进子进程


class RecordingLoader(unittest.TestLoader):
    """记下 unittest discover 真正收到过哪些模块。"""

    def __init__(self):
        super().__init__()
        self.seen_modules = []

    def loadTestsFromModule(self, module, *args, **kwargs):
        self.seen_modules.append(module.__name__)
        return super().loadTestsFromModule(module, *args, **kwargs)


def walk(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from walk(t)
        else:
            yield t


def load(pattern=TEST_PATTERN):
    """跟 `python3 -m unittest discover -s tests` 一样找测试，并记下 discover 收到的模块。"""
    loader = RecordingLoader()
    tests = list(walk(loader.discover(os.path.join(ROOT, "tests"), pattern=pattern)))
    return tests, loader.errors, loader.seen_modules


def test_module(test_id):
    """普通 unittest 编号是 模块.类.方法；嵌套包的模块名也按这个取。"""
    parts = test_id.split(".")
    return ".".join(parts[:-2]) if len(parts) >= 3 else parts[0]


def test_files():
    """tests/ 下所有匹配 test_*.py 的文件，含子目录。返回（相对路径、应有的模块名）。"""
    base = os.path.join(ROOT, "tests")
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if not fnmatch.fnmatchcase(name, TEST_PATTERN):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, base)
            module = os.path.splitext(rel)[0].replace(os.sep, ".")
            out.append((rel, module))
    return sorted(out)


def undiscovered_test_files(seen_modules):
    """文件系统里有、unittest discover 没收到的测试文件。"""
    seen = set(seen_modules)
    return [rel for rel, module in test_files() if module not in seen]


def digest(ids):
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()[:12]


def read_durations(path=DURATIONS):
    """读历史耗时表。返回 {模块: (秒, 当时条数)}, 问题。"""
    rows, bad = {}, []
    try:
        f = open(path, encoding="utf-8")
    except OSError as e:
        return {}, ["历史耗时表读不了：%s" % e]
    with f:
        for no, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) != 3:
                bad.append(f"历史耗时表第 {no} 行不是三列：{line}")
                continue
            module, sec_s, count_s = parts
            if not re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*test_[A-Za-z0-9_]+", module):
                bad.append(f"历史耗时表第 {no} 行模块名不对：{module}")
                continue
            try:
                sec, count = int(sec_s), int(count_s)
            except ValueError:
                bad.append(f"历史耗时表第 {no} 行秒数或条数不是整数：{line}")
                continue
            if sec < 0 or count <= 0:
                bad.append(f"历史耗时表第 {no} 行秒数不能小于 0、条数要大于 0：{line}")
                continue
            if module in rows:
                bad.append("历史耗时表模块重复：" + module)
                continue
            rows[module] = (sec, count)
    return rows, bad


def estimate(counts, rows):
    """按历史耗时估每个测试文件当前的秒数；没有历史的按已知文件的平均单条耗时估。"""
    present = [(sec, count) for module, (sec, count) in rows.items() if module in counts]
    avg = sum(sec for sec, _ in present) / sum(count for _, count in present) if present and sum(count for _, count in present) else 0.7
    out = {}
    for module, count in counts.items():
        if module in rows:
            sec, old_count = rows[module]
            out[module] = max(1.0, sec * count / old_count)
        else:
            out[module] = max(1.0, count * avg)
    return out, avg


def brief(items, limit=5):
    items = list(items)
    more = "" if len(items) <= limit else "……"
    return "、".join(map(str, items[:limit])) + more


def over_limit(info, limit=SHARD_LIMIT):
    """超过每片上限、又不是单个文件自己撑起来的片。"""
    bad = []
    for shard, total in sorted(info["totals"].items()):
        if total <= limit:
            continue
        modules = info["modules"][shard]
        if len(modules) == 1 and info["estimates"][modules[0]] > limit:
            continue
        bad.append(f"第 {shard} 片预估 {total:.0f} 秒，超过每片上限 {limit} 秒；提高 SHARD_COUNT 或更新耗时表")
    return bad


def partition_bad(part, every, shard_count):
    """核对一组分片：片数等于固定片数、两两不相交、并集正好是 discover 出的全量。"""
    bad = []
    if len(part) != shard_count:
        bad.append(f"片数要是 {shard_count}，实际分出 {len(part)} 片")

    owners = {}
    overlap = []
    flat = []
    for shard in sorted(part):
        for test_id in part[shard]:
            flat.append(test_id)
            if test_id in owners:
                overlap.append(f"{test_id}（第 {owners[test_id]} 片和第 {shard} 片）")
            else:
                owners[test_id] = shard
    if overlap:
        bad.append("各片不是两两不相交：" + brief(overlap))

    if sorted(flat) != sorted(every):
        missing = sorted(set(every) - set(flat))
        extra = sorted(set(flat) - set(every))
        detail = []
        if missing:
            detail.append("缺 " + brief(missing))
        if extra:
            detail.append("多 " + brief(extra))
        if not detail:
            detail.append("编号重复或顺序对不上")
        bad.append("各片并集不等于 unittest discover 出的全量：" + "；".join(detail))

    empty = [i for i in part if not part[i]]
    if empty:
        bad.append("有空的分片：" + "、".join(map(str, empty)))
    return bad


def build(shard_count=SHARD_COUNT):
    """返回（{片号: 测试编号}, 问题, 分片细节）。只按测试文件分，同一份代码分法确定。"""
    tests, errors, seen_modules = load()
    every = [t.id() for t in tests]
    counts = collections.Counter(test_module(i) for i in every)
    rows, bad = read_durations()
    bad = list(bad)
    bad += ["测试文件导入失败：" + e.strip().splitlines()[-1] for e in errors]
    missing_files = undiscovered_test_files(seen_modules)
    bad += ["tests/ 下有测试文件没被 unittest discover 收进来：" + rel for rel in missing_files]
    dup = sorted(i for i, n in collections.Counter(every).items() if n > 1)
    bad += ["全量里编号重复：" + i for i in dup]
    if not isinstance(shard_count, int) or shard_count <= 0:
        bad.append("片数要是正整数")
        shard_count = SHARD_COUNT

    estimates, avg = estimate(counts, rows)
    modules = {i: [] for i in range(1, shard_count + 1)}
    totals = {i: 0.0 for i in range(1, shard_count + 1)}
    for module, sec in sorted(estimates.items(), key=lambda x: (-x[1], x[0])):
        shard = min(totals, key=lambda i: (totals[i], i))
        modules[shard].append(module)
        totals[shard] += sec

    by_module = {m: [] for m in counts}
    for i in every:
        by_module[test_module(i)].append(i)
    part = {i: sorted(x for m in modules[i] for x in by_module[m]) for i in modules}
    bad += partition_bad(part, every, shard_count)

    info = {
        "every": every, "counts": counts, "estimates": estimates, "average": avg,
        "modules": {i: sorted(modules[i]) for i in modules}, "totals": totals,
        "unknown": sorted(set(counts) - set(rows)),
        "stale": sorted(set(rows) - set(counts)),
    }
    bad += over_limit(info)
    return part, bad, info


def print_plan(part, info):
    total = len(info["every"])
    print(f"全量 {total} 条，{len(info['counts'])} 个测试文件，分 {len(part)} 片，编号指纹 {digest(info['every'])}")
    for i in sorted(part):
        print(f"第 {i} 片：{len(part[i])} 条，{len(info['modules'][i])} 个文件，预估 {info['totals'][i]:.0f} 秒")
        print("  " + " ".join(info["modules"][i]))
    heavy = [(m, sec) for m, sec in sorted(info["estimates"].items()) if sec > SHARD_LIMIT]
    if heavy:
        print("单个测试文件自己超过每片上限（不拆文件，加片也降不下来）：" + "、".join(f"{m} {sec:.0f} 秒" for m, sec in heavy))
    if info["unknown"]:
        print("没有历史时长、按条数估的文件：" + "、".join(info["unknown"]))
    if info["stale"]:
        print("历史耗时表里已没有这个文件（不影响分片，下次更新表时删掉）：" + "、".join(info["stale"]))


def split(shard_count=SHARD_COUNT):
    """返回（{片号: 测试编号}, 问题），并打印这一版分法。"""
    part, bad, info = build(shard_count)
    print_plan(part, info)
    return part, bad


def one(module, ids_file, out_file):
    """子进程：只跑一个文件里选中的编号，把跑到的、跳过的写成 JSON。"""
    with open(ids_file, encoding="utf-8") as f:
        ids = set(json.load(f))
    pattern = module.rsplit(".", 1)[-1] + ".py"
    tests, errors, _ = load(pattern)
    tests = [t for t in tests if test_module(t.id()) == module]
    ran = []

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            ran.append(test.id())
            super().startTest(test)

    picked = unittest.TestSuite(t for t in tests if t.id() in ids)
    r = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(picked)
    skipped = [[t.id(), why] for t, why in r.skipped]
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"ran": ran, "skipped": skipped}, f)
    return 0 if r.wasSuccessful() and not errors else 1


def scope():
    """CI 作业在系统服务里，不在用户会话里；有用户总线就放进用户级 scope 跑，跟平时登录后跑一样。"""
    try:
        ok = subprocess.run(["systemctl", "--user", "show", "-p", "Version"], capture_output=True, env=ENV).returncode == 0
    except OSError:
        ok = False
    return ["systemd-run", "--user", "--scope", "-q", "--"] if ok else []


def run(shard, shard_count=SHARD_COUNT):
    part, bad = split(shard_count)
    if bad:
        print("\n".join(bad))
        return 1
    if shard not in part:
        print(f"片号要是 1 到 {len(part)}，收到 {shard}")
        return 2
    ids, pre = part[shard], scope()
    rows, ran, skipped, failed = [], [], [], False
    with tempfile.TemporaryDirectory(dir=os.environ.get("RUNNER_TEMP")) as tmp:
        ids_file, out_file = os.path.join(tmp, "ids.json"), os.path.join(tmp, "out.json")
        with open(ids_file, "w", encoding="utf-8") as f:
            json.dump(ids, f)
        for module in sorted({test_module(i) for i in ids}):
            want = sum(test_module(i) == module for i in ids)
            if os.path.exists(out_file):
                os.remove(out_file)
            t0 = time.time()
            p = subprocess.run([*pre, "timeout", "-k", "10", str(FILE_LIMIT), sys.executable, os.path.abspath(__file__),
                                "_one", module, ids_file, out_file],
                               cwd=ROOT, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
            got = {"ran": [], "skipped": []}
            if os.path.exists(out_file):
                with open(out_file, encoding="utf-8") as f:
                    got = json.load(f)
            ran += got["ran"]
            skipped += got["skipped"]
            rows.append((time.time() - t0, f"rc={p.returncode}  {module}  {len(got['ran'])}/{want} 条"))
            print(f"{rows[-1][0]:6.0f}s  {rows[-1][1]}", flush=True)
            if p.returncode:
                failed = True
                print(f"::group::{module} 的输出\n{p.stdout}\n::endgroup::", flush=True)
    print("\n== 耗时（从慢到快）")
    for s, text in sorted(rows, reverse=True):
        print(f"{s:6.0f}s  {text}")
    print("\n== 跳过的测试")
    print("\n".join(f"{i}：{why}" for i, why in skipped) or "没有跳过的")
    same = sorted(ran) == ids
    print(f"\n该跑 {len(ids)} 条，跑到 {len(ran)} 条，{'编号一致' if same else '编号对不上'}，指纹 {digest(ran)}")
    return 1 if failed or skipped or not same else 0


def positive_int(text):
    try:
        n = int(text)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def matrix():
    part, bad, info = build(SHARD_COUNT)
    if bad or not part:
        print("\n".join(bad) or "分不出测试片", file=sys.stderr)
        return 1
    print(json.dumps(list(range(1, SHARD_COUNT + 1)), separators=(",", ":")))
    return 0


def main(argv):
    sys.path[0] = os.getcwd()   # 跟 python3 -m unittest 一样，不让脚本目录盖住别的模块
    if argv and argv[0] == "check" and len(argv) in (1, 2):
        shard_count = positive_int(argv[1]) if len(argv) == 2 else SHARD_COUNT
        if not shard_count:
            print("片数要是正整数", file=sys.stderr)
            return 2
        bad = split(shard_count)[1]
        print("\n".join(bad) or "对得上")
        return 1 if bad else 0
    if argv == ["matrix"]:
        return matrix()
    if argv == ["count"]:
        print(SHARD_COUNT)
        return 0
    if len(argv) in (2, 3) and argv[0] == "run":
        shard = positive_int(argv[1])
        shard_count = positive_int(argv[2]) if len(argv) == 3 else SHARD_COUNT
        if shard and shard_count:
            return run(shard, shard_count)
        print("片号和片数都要是正整数", file=sys.stderr)
        return 2
    if len(argv) == 4 and argv[0] == "_one":
        return one(*argv[1:])
    print("用法：split_tests.py check [片数] | matrix | count | run <片号> [片数]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
