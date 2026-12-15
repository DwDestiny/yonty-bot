"""把全量测试切成几片，分给 CI 的 GitHub 机器并行跑。

Input: tests/ 下所有 test_*.py、scripts/ci/test-durations.txt（测试文件历史耗时：模块或 模块.类、秒、当时的条数）。
Output: `check` 核对分法；`matrix` 给 GitHub Actions 输出片号和片数；`count` 输出自动片数；`run <片号> [片数]` 先核对，再按文件跑这一片，打印耗时、跳过的和条数（环境变量 SPLIT_TIMES_OUT 给了路径就把各文件实测秒数和条数写成 `模块 秒 条数` 一行一个，供 CI 作业产物汇总）；
    `compare <实测文件或目录>...` 把产物里的实测和耗时表比对，实测比表里大一倍且超过 60 秒、或条数涨了一半以上，逐行警告并给出可直接粘贴的新行（退出码仍是 0：一个慢跑不该卡合并）；
    `update <gh run view --log 的输出文件>...` 按一次 CI 运行的日志重写耗时表。
    核对不过、有测试没过、有测试被跳过、跑到的编号和该跑的对不上，退出码都是 1。
Pos: .github/workflows/ci.yml 的测试 matrix 作业用它。普通片数按预估总时长自动算；超过每片上限的单个文件各占一片。
    分法按历史耗时贪心装箱；同一份代码每次分法一样。单个文件超过每片上限时按测试类拆到多片（类不拆，按 模块.类 选）；类级历史没有时按条数比例分摊文件耗时。
"""
import collections
import fnmatch
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DURATIONS = os.path.join(ROOT, "scripts", "ci", "test-durations.txt")
SHARD_TARGET = 120   # 普通片的目标预估秒数；比上限低，给估计误差留余量
SHARD_LIMIT = 150   # 每片预估秒数上限；单个文件自己超过时例外，只占一片并列出来
UNKNOWN_TEST_SECONDS = 5.0   # 没有历史耗时的文件按单条 5 秒保守估（2026-12 的历史表里约 98% 单条不超过它）；跑过全量后更新耗时表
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


def test_class(test_id):
    """普通 unittest 编号是 模块.类.方法；返回 模块.类。"""
    return ".".join(test_id.split(".")[:-1])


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
            if not re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*test_[A-Za-z0-9_]+(?:\.[A-Za-z_][A-Za-z0-9_]*)?", module):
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
    """按历史耗时估每个测试文件当前的秒数；没有历史的按保守的单条耗时估。"""
    out = {}
    for module, count in counts.items():
        if module in rows:
            sec, old_count = rows[module]
            out[module] = max(1.0, sec * count / old_count)
        else:
            out[module] = max(1.0, count * UNKNOWN_TEST_SECONDS)
    return out


def class_key(key):
    """时长表/单元的键是类级的（模块.类）还是文件级的：尾段不是 test_ 开头就是类。"""
    return not key.rsplit(".", 1)[-1].startswith("test_")


def build_units(every, counts, rows):
    """返回（{单元键: 预估秒}, {单元键: [测试编号]}, {模块: 文件级预估秒}, [被按类拆开的模块]）。
    单元键是模块（整文件一个单元）或 模块.类（超每片上限的文件按类拆开；类不拆）。
    类级耗时表里有这一类就按它折算，没有时按条数比例分摊文件预估；单个类自己超上限的照占一片（没法再拆）。"""
    module_est = estimate(counts, rows)
    by_module_cls = {}
    for i in every:
        module, clskey = test_module(i), test_class(i)
        by_module_cls.setdefault(module, {}).setdefault(clskey, []).append(i)
    units, unit_ids = {}, {}
    for module, est in module_est.items():
        classes = by_module_cls.get(module, {})
        if est <= SHARD_LIMIT or len(classes) <= 1:
            units[module] = est
            unit_ids[module] = sorted(x for ids in classes.values() for x in ids)
            continue
        for clskey, ids in sorted(classes.items()):
            row = rows.get(clskey)
            n = len(ids)
            if row:
                sec, old_n = row
                u = max(1.0, sec * n / old_n)
            else:
                u = max(1.0, est * n / counts[module])   # 没有类级历史：按条数比例分摊文件预估
            units[clskey] = u
            unit_ids[clskey] = sorted(ids)
    split_list = sorted(m for m in module_est if module_est[m] > SHARD_LIMIT and len(by_module_cls.get(m, {})) > 1)
    return units, unit_ids, module_est, split_list


def brief(items, limit=5):
    items = list(items)
    more = "" if len(items) <= limit else "……"
    return "、".join(map(str, items[:limit])) + more


def heavy_modules(estimates):
    """自己超过每片上限、必须各占一片的测试文件。"""
    return sorted((m for m, sec in estimates.items() if sec > SHARD_LIMIT), key=lambda m: (-estimates[m], m))


def pack_modules(estimates, shard_count):
    """把测试文件装进指定片数。超重文件先按顺序各占一片，其余按耗时贪心装箱。"""
    modules = {i: [] for i in range(1, shard_count + 1)}
    totals = {i: 0.0 for i in range(1, shard_count + 1)}
    pinned = set()
    for shard, module in enumerate(heavy_modules(estimates), 1):
        if shard > shard_count:
            break
        modules[shard].append(module)
        totals[shard] += estimates[module]
        pinned.add(module)

    flexible = list(range(len(pinned) + 1, shard_count + 1))
    if not flexible:
        flexible = list(range(1, shard_count + 1))   # 手动给少了片数时先装完，错误由 build 报
    for module, sec in sorted((x for x in estimates.items() if x[0] not in pinned), key=lambda x: (-x[1], x[0])):
        shard = min(flexible, key=lambda i: (totals[i], i))
        modules[shard].append(module)
        totals[shard] += sec
    return modules, totals


def over_limit_shards(modules, totals, estimates, limit=SHARD_LIMIT):
    """超过每片上限、又不是单个超重文件自己撑起来的片号。"""
    out = []
    for shard, total in sorted(totals.items()):
        if total <= limit:
            continue
        if len(modules[shard]) == 1 and estimates[modules[shard][0]] > limit:
            continue
        out.append(shard)
    return out


def base_shard_count(estimates):
    """按总预估时长算出的起始片数：普通文件按目标值折算，超重文件各占一片。"""
    if not estimates:
        return 1
    heavy = len(heavy_modules(estimates))
    normal = [(m, sec) for m, sec in estimates.items() if sec <= SHARD_LIMIT]
    if not normal:
        return heavy
    total = sum(sec for _, sec in normal)
    normal_shards = min(len(normal), max(1, math.ceil(total / SHARD_TARGET)))
    return heavy + normal_shards


def automatic_shard_count(estimates):
    """自动片数。起始值按总预估时长算；不可分割的文件装不进上限时，继续加片。"""
    if not estimates:
        return 1
    for count in range(base_shard_count(estimates), len(estimates) + 1):
        modules, totals = pack_modules(estimates, count)
        if not over_limit_shards(modules, totals, estimates):
            return count
    return len(estimates)


def over_limit(info, limit=SHARD_LIMIT):
    """超过每片上限、又不是单个文件自己撑起来的片。"""
    bad = []
    for shard in over_limit_shards(info["modules"], info["totals"], info["estimates"], limit):
        total = info["totals"][shard]
        bad.append(f"第 {shard} 片预估 {total:.0f} 秒，超过每片上限 {limit} 秒；片数太少或耗时表不准")
    return bad


def partition_bad(part, every, shard_count):
    """核对一组分片：片数等于预定片数、两两不相交、并集正好是 discover 出的全量。"""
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


def build(shard_count=None):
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

    estimates, unit_ids, module_est, split_list = build_units(every, counts, rows)
    automatic = automatic_shard_count(estimates)
    if shard_count is None:
        shard_count = automatic
    elif not isinstance(shard_count, int) or shard_count <= 0:
        bad.append("片数要是正整数")
        shard_count = automatic

    heavy = heavy_modules(estimates)
    minimum = len(heavy) + (1 if len(estimates) > len(heavy) else 0)
    if shard_count < minimum:
        bad.append(f"超过每片上限、拆不开的单元各占一片，剩余单元至少还要一片；片数至少是 {minimum}，收到 {shard_count}")
    modules, totals = pack_modules(estimates, shard_count)

    part = {i: sorted(x for u in modules[i] for x in unit_ids.get(u, [])) for i in modules}
    bad += partition_bad(part, every, shard_count)

    live_cls = {test_class(i) for i in every}
    stale = sorted(k for k in rows if (k in live_cls if class_key(k) else k in counts) is False)
    info = {
        "every": every, "counts": counts, "estimates": estimates,
        "modules": {i: sorted(modules[i]) for i in modules}, "totals": totals,
        "unknown": sorted(set(counts) - {k for k in rows if not class_key(k)}),
        "stale": stale,
        "shard_count": shard_count, "base_shard_count": base_shard_count(estimates),
        "automatic_shard_count": automatic,
        "split_files": split_list, "module_estimates": module_est,
    }
    bad += over_limit(info)
    return part, bad, info


def estimate_notes(info):
    """估计口径里需要人看见的几行：超重单文件、没有历史的文件、耗时表里的旧文件。
    没有历史的文件按整文件的估时写（module_estimates 每个文件都有值）：没有历史的大文件按保守值估会超过每片上限、被按类拆开，
    estimates 里只有它各个类的键，查不到整文件。"""
    lines = []
    heavy = [(m, info["estimates"][m]) for m in heavy_modules(info["estimates"])]
    if heavy:
        lines.append("拆不开仍超每片上限、各占一片的单元：" + "、".join(f"{m} {sec:.0f} 秒" for m, sec in heavy))
    if info["unknown"]:
        unknown = "、".join(f"{m}（{info['counts'][m]} 条，估 {info['module_estimates'][m]:.0f} 秒）" for m in info["unknown"])
        lines.append(f"没有历史时长、按每条 {UNKNOWN_TEST_SECONDS:.0f} 秒保守估的文件：" + unknown)
    if info["stale"]:
        lines.append("历史耗时表里已没有这个文件（不影响分片，下次更新表时删掉）：" + "、".join(info["stale"]))
    return lines


def print_plan(part, info):
    total = len(info["every"])
    print(f"全量 {total} 条，{len(info['counts'])} 个测试文件，分 {len(part)} 片"
          f"（目标 {SHARD_TARGET} 秒/片，上限 {SHARD_LIMIT} 秒/片），编号指纹 {digest(info['every'])}")
    for i in sorted(part):
        print(f"第 {i} 片：{len(part[i])} 条，{len(info['modules'][i])} 个文件，预估 {info['totals'][i]:.0f} 秒")
        print("  " + " ".join(info["modules"][i]))
    if info.get("split_files"):
        print("超过每片上限、按测试类拆到多片的文件：" + "、".join(info["split_files"]))
    for line in estimate_notes(info):
        print(line)


def split(shard_count=None):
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

    class_times = {}

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            ran.append(test.id())
            self._yb_t0 = time.monotonic()
            super().startTest(test)

        def stopTest(self, test):
            cls = class_times.setdefault(test_class(test.id()), [0.0, 0])
            cls[0] += time.monotonic() - self._yb_t0
            cls[1] += 1
            super().stopTest(test)

    picked = unittest.TestSuite(t for t in tests if t.id() in ids)
    r = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(picked)
    skipped = [[t.id(), why] for t, why in r.skipped]
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"ran": ran, "skipped": skipped, "class_times": class_times}, f)
    return 0 if r.wasSuccessful() and not errors else 1


def scope():
    """CI 作业在系统服务里，不在用户会话里；有用户总线就放进用户级 scope 跑，跟平时登录后跑一样。"""
    try:
        ok = subprocess.run(["systemctl", "--user", "show", "-p", "Version"], capture_output=True, env=ENV).returncode == 0
    except OSError:
        ok = False
    return ["systemd-run", "--user", "--scope", "-q", "--"] if ok else []


def run(shard, shard_count=None):
    part, bad = split(shard_count)
    if bad:
        print("\n".join(bad))
        return 1
    if shard not in part:
        print(f"片号要是 1 到 {len(part)}，收到 {shard}")
        return 2
    ids, pre = part[shard], scope()
    total_classes = {}
    for i in [x for shard_ids in part.values() for x in shard_ids]:
        total_classes.setdefault(test_module(i), set()).add(test_class(i))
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
            sec = time.time() - t0
            rows.append((sec, f"rc={p.returncode}  {module}  {len(got['ran'])}/{want} 条"))
            print(f"{rows[-1][0]:6.0f}s  {rows[-1][1]}", flush=True)
            ct = got.get("class_times") or {}
            if len(total_classes.get(module, ())) > 1:   # 整个文件多类才打印类级行（拆到多片时每一片常只带一类，也要记）：单类文件的类行和文件行重复，是噪音
                for clskey in sorted(ct):
                    csec, cn = ct[clskey]
                    if cn and class_key(clskey):
                        crow = f"rc={p.returncode}  {clskey}  {cn}/{cn} 条"
                        rows.append((csec, crow))
                        print(f"{csec:6.0f}s  {crow}", flush=True)
            if p.returncode:
                failed = True
                print(f"::group::{module} 的输出\n{p.stdout}\n::endgroup::", flush=True)
    times_out = os.environ.get("SPLIT_TIMES_OUT")
    if times_out:
        with open(times_out, "w", encoding="utf-8") as f:
            for sec, text in rows:
                m = re.match(r"rc=\d+\s+(\S+)\s+(\d+)/(\d+) 条", text)
                if m:
                    f.write(f"{m.group(1)} {int(round(sec))} {m.group(3)}\n")
    print("\n== 耗时（从慢到快）")
    for s, text in sorted(rows, reverse=True):
        print(f"{s:6.0f}s  {text}")
    print("\n== 跳过的测试")
    print("\n".join(f"{i}：{why}" for i, why in skipped) or "没有跳过的")
    same = sorted(ran) == ids
    print(f"\n该跑 {len(ids)} 条，跑到 {len(ran)} 条，{'编号一致' if same else '编号对不上'}，指纹 {digest(ran)}")
    return 1 if failed or skipped or not same else 0


LOG_ROW = re.compile(r"(\d+)s\s+rc=(\d+)\s+((?:[A-Za-z_][A-Za-z0-9_]*\.)*test_[A-Za-z0-9_]+(?:\.[A-Za-z_][A-Za-z0-9_]*)?)\s+(\d+)/(\d+)\s*条")


def read_measured(paths):
    """实测秒数和条数：SPLIT_TIMES_OUT 产物（`模块 秒 条数` 一行一个）或 gh run view --log 的输出。
    日志里同一行在每个片的内联打印和末尾汇总各出现一次：按（作业，模块）去重取大，再跨作业按模块相加（同一个模块可能在多个作业跑）。
    返回 {模块: (秒, 条数)}。条数取历次里最大的（跑得全的那次）。"""
    rows = {}
    for path in paths:
        if os.path.isdir(path):
            paths += sorted(os.path.join(path, x) for x in os.listdir(path) if os.path.isfile(os.path.join(path, x)))
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        per_job = {}
        is_times_file = False
        for line in text.splitlines():
            parts = line.split()
            if len(parts) == 3 and re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*test_[A-Za-z0-9_]+(?:\.[A-Za-z_][A-Za-z0-9_]*)?", parts[0]) and parts[1].isdigit() and parts[2].isdigit():
                module, sec, cnt = parts[0], int(parts[1]), int(parts[2])   # SPLIT_TIMES_OUT 产物一行
                key = (os.path.basename(path), module)
                per_job[key] = (max(sec, per_job.get(key, (0, 0))[0]), max(cnt, per_job.get(key, (0, 0))[1]))
                is_times_file = True
                continue
            m = LOG_ROW.search(line)
            if not m or is_times_file:
                continue
            job = line.split("\t", 1)[0] if "\t" in line else os.path.basename(path)
            sec, module, cnt = int(m.group(1)), m.group(3), int(m.group(5))
            key = (job, module)
            per_job[key] = (max(sec, per_job.get(key, (0, 0))[0]), max(cnt, per_job.get(key, (0, 0))[1]))
        for (_, module), (sec, cnt) in per_job.items():
            old_sec, old_cnt = rows.get(module, (0, 0))
            rows[module] = (old_sec + sec, max(old_cnt, cnt))
    return rows


def compare_rows(measured, rows):
    """实测和耗时表比对。返回警告行：实测比表里大一倍且超过 60 秒、或条数涨了一半以上，给出可直接粘贴的新行。"""
    out = []
    for module in sorted(m for m in measured if not class_key(m)):
        sec, cnt = measured[module]
        if module not in rows:
            out.append(f"警告：{module} 耗时表里没有（实测 {sec} 秒 {cnt} 条），新行：{module} {sec} {cnt}")
            continue
        old_sec, old_cnt = rows[module]
        if sec > 2 * old_sec and sec > 60:
            out.append(f"警告：{module} 实测 {sec} 秒，比表里 {old_sec} 秒大一倍多；可粘贴的新行：{module} {sec} {cnt}")
        if cnt > old_cnt * 3 // 2:
            scaled = max(1, round(old_sec * cnt / old_cnt))
            out.append(f"警告：{module} 条数 {old_cnt} 涨到 {cnt}（按比例估 {scaled} 秒）；可粘贴的新行：{module} {scaled} {cnt}")
    return out


def compare(paths):
    measured = read_measured(list(paths))
    if not measured:
        print("没读到实测行（SPLIT_TIMES_OUT 产物或 gh 日志里的 `NNNs rc=… test_x a/b 条`）", file=sys.stderr)
        return 2
    rows, bad = read_durations()
    if bad:
        print("\n".join(bad), file=sys.stderr)
        return 1
    warns = compare_rows(measured, rows)
    print("\n".join(warns) or "实测和耗时表对得上，没有要警告的")
    return 0


def update(paths):
    """按一次 CI 运行的日志（gh run view --log 的输出文件）重写耗时表：见过的模块实测写回（条数一并），
    没见过的旧行保留、新模块补在末尾；注释行不动。第一行注释记下这次更新。"""
    measured = read_measured(list(paths))
    if not measured:
        print("日志里没读到 `NNNs rc=… test_x a/b 条` 行，表不动", file=sys.stderr)
        return 2
    rows, bad = read_durations()
    if bad:
        print("\n".join(bad), file=sys.stderr)
        return 1
    with open(DURATIONS, encoding="utf-8") as f:
        lines = f.read().splitlines()
    out, seen, new_keys = [], set(), sorted(set(measured) - set(rows))
    stamp = "# 本表由 split_tests.py update 按最近一次 CI 运行的实测刷新过；秒数是 CI 机器实测、模块跨作业相加；模块.类 行是类级实测。"

    def cls_rows(module):
        """这个模块在实测里有、表里还没有的类级行（排在模块行后面）。"""
        emitted = []
        for k in sorted(m for m in measured if class_key(m) and m.rsplit(".", 1)[0] == module and m not in rows and m not in seen):
            sec, cnt = measured[k]
            if sec > 0 and cnt > 0:
                emitted.append(f"{k} {sec} {cnt}")
                seen.add(k)
        return emitted

    for line in lines:
        parts = line.split()
        key = parts[0] if len(parts) == 3 and not line.startswith("#") else ""
        if key and key in measured:
            sec, cnt = measured[key]
            if sec > 0 and cnt > 0:
                line = f"{key} {sec} {cnt}"
                seen.add(key)
        if line.startswith("# 本表由 split_tests.py update"):
            line = stamp
        out.append(line)
        if key and not class_key(key):
            out.extend(cls_rows(key))
    if not any(x.startswith("# 本表由 split_tests.py update") for x in out):
        out.insert(0, stamp)
    new_modules = sorted(k for k in new_keys if not class_key(k) and k not in seen)
    for module in new_modules:
        sec, cnt = measured[module]
        out.append(f"{module} {sec} {cnt}")
        seen.add(module)
        out.extend(cls_rows(module))
    for k in sorted(k for k in new_keys if class_key(k) and k not in seen):   # 模块行不在这次实测、类行在的（少见），补尾
        sec, cnt = measured[k]
        if sec > 0 and cnt > 0:
            out.append(f"{k} {sec} {cnt}")
    with open(DURATIONS, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    changed = sorted(m for m in seen if rows.get(m) != measured[m])
    print(f"耗时表已重写：更新 {len(seen)} 行（数值变了 {len(changed)} 行），新增模块 {len(new_modules)} 个，保留没见到的旧行 {len(set(rows) - seen)} 行")
    return 0


def positive_int(text):
    try:
        n = int(text)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def matrix():
    """给 CI 输出同一份分片结果：片号列表和片数。估计口径的说明写到 stderr，供作业日志查看。"""
    part, bad, info = build()
    for line in estimate_notes(info):
        print(line, file=sys.stderr)
    if bad or not part:
        print("\n".join(bad) or "分不出测试片", file=sys.stderr)
        return 1
    payload = {"shard_count": len(part), "shards": list(range(1, len(part) + 1))}
    print(json.dumps(payload, separators=(",", ":")))
    return 0


def count():
    part, bad, info = build()
    if bad:
        print("\n".join(bad), file=sys.stderr)
        return 1
    print(info["shard_count"])
    return 0


def main(argv):
    sys.path[0] = os.getcwd()   # 跟 python3 -m unittest 一样，不让脚本目录盖住别的模块
    if argv and argv[0] == "check" and len(argv) in (1, 2):
        shard_count = positive_int(argv[1]) if len(argv) == 2 else None
        if len(argv) == 2 and not shard_count:
            print("片数要是正整数", file=sys.stderr)
            return 2
        bad = split(shard_count)[1]
        print("\n".join(bad) or "对得上")
        return 1 if bad else 0
    if argv == ["matrix"]:
        return matrix()
    if argv == ["count"]:
        return count()
    if len(argv) in (2, 3) and argv[0] == "run":
        shard = positive_int(argv[1])
        shard_count = positive_int(argv[2]) if len(argv) == 3 else None
        if shard and (len(argv) == 2 or shard_count):
            return run(shard, shard_count)
        print("片号和片数都要是正整数", file=sys.stderr)
        return 2
    if len(argv) == 4 and argv[0] == "_one":
        return one(*argv[1:])
    if len(argv) >= 2 and argv[0] == "compare":
        return compare(argv[1:])
    if len(argv) >= 2 and argv[0] == "update":
        return update(argv[1:])
    print("用法：split_tests.py check [片数] | matrix | count | run <片号> [片数] | compare <实测文件或目录>... | update <gh 日志文件>...")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
