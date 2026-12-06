"""把全量测试切成几片，分给 CI 的 GitHub 机器并行跑。

Input: tests/test_*.py、scripts/ci/test-durations.txt（测试文件历史耗时：模块、秒、当时的条数）。
Output: `check` 核对分法；`matrix` 给 GitHub Actions 输出片号；`run <片号> [片数]` 先核对，再按文件跑这一片，打印耗时、跳过的和条数。
    核对不过、有测试没过、有测试被跳过、跑到的编号和该跑的对不上，退出码都是 1。
Pos: .github/workflows/ci.yml 的测试 matrix 作业用它。分法按文件历史耗时贪心装箱；同一份代码每次分法一样。
"""
import collections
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
SHARD_COUNT = 7   # 片数。matrix 也由这里出，改这一个数就换片数
FILE_LIMIT = 900   # 单个测试文件的秒数上限
ENV = dict(os.environ)   # 枚举要导入全部测试文件，它们改的环境变量不带进子进程


def walk(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from walk(t)
        else:
            yield t


def load(pattern="test_*.py"):
    """跟 `python3 -m unittest discover -s tests` 一样找测试。"""
    loader = unittest.TestLoader()
    tests = list(walk(loader.discover(os.path.join(ROOT, "tests"), pattern=pattern)))
    return tests, loader.errors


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
            if not re.fullmatch(r"test_[A-Za-z0-9_]+", module):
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


def build(shard_count=SHARD_COUNT):
    """返回（{片号: 测试编号}, 问题, 分片细节）。只按测试文件分，同一份代码分法确定。"""
    tests, errors = load()
    every = [t.id() for t in tests]
    counts = collections.Counter(i.split(".")[0] for i in every)
    rows, bad = read_durations()
    bad = list(bad)
    bad += ["测试文件导入失败：" + e.strip().splitlines()[-1] for e in errors]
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
        by_module[i.split(".")[0]].append(i)
    part = {i: sorted(x for m in modules[i] for x in by_module[m]) for i in modules}
    flat = [x for i in sorted(part) for x in part[i]]
    if sorted(flat) != sorted(every):
        bad.append("各片相加不等于全量")
    if len(flat) != len(set(flat)):
        bad.append("各片里有重复编号")
    empty = [i for i in part if not part[i]]
    if empty:
        bad.append("有空的分片：" + "、".join(map(str, empty)))

    info = {
        "every": every, "counts": counts, "estimates": estimates, "average": avg,
        "modules": {i: sorted(modules[i]) for i in modules}, "totals": totals,
        "unknown": sorted(set(counts) - set(rows)),
        "stale": sorted(set(rows) - set(counts)),
    }
    return part, bad, info


def print_plan(part, info):
    total = len(info["every"])
    print(f"全量 {total} 条，{len(info['counts'])} 个测试文件，分 {len(part)} 片，编号指纹 {digest(info['every'])}")
    for i in sorted(part):
        print(f"第 {i} 片：{len(part[i])} 条，{len(info['modules'][i])} 个文件，预估 {info['totals'][i]:.0f} 秒")
        print("  " + " ".join(info["modules"][i]))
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
    tests, errors = load(module + ".py")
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
        for module in sorted({i.split(".")[0] for i in ids}):
            want = sum(i.split(".")[0] == module for i in ids)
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
    if len(argv) in (2, 3) and argv[0] == "run":
        shard = positive_int(argv[1])
        shard_count = positive_int(argv[2]) if len(argv) == 3 else SHARD_COUNT
        if shard and shard_count:
            return run(shard, shard_count)
        print("片号和片数都要是正整数", file=sys.stderr)
        return 2
    if len(argv) == 4 and argv[0] == "_one":
        return one(*argv[1:])
    print("用法：split_tests.py check [片数] | matrix | run <片号> [片数]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
