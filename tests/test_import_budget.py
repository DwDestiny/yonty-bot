"""服务主模块的导入初始化预算：bridge 及其拉起的模块在干净子进程里加载，共享模块不许重复执行；跑起来一轮以后也一样。
同一个进程里先后起两个实例时，共享模块各实例各一份，不接着用前一个实例留下的那一份（它按自己所在目录读前一个实例的 config.json）。

Input:  scaffold 生成的临时实例（启动那一段）；test_accept_flow.Inst 的临时实例（跑起来那一段：假 IM、假模型；两个实例那一条直接在本进程里起）。
        每个测量进程把按路径执行模块源文件的次数记进同一个日志
Output: unittest 结果
Pos:    tests/ 下的行为预算测试，不连 IM、不连真智能体
"""
import collections
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 这些是同实例里的共享地基模块：词表、状态写入口、安全路径、时区和能力词表执行一次后按真实文件身份（设备号+inode）、文件状态
# 和模块所在的真实目录缓存：同一个实例的文件经实例目录、current/ 软链、releases/<版本>/ 哪条路径进来都是同一个真实目录、同一份；不同实例各一份。
# 判据只数模块源文件 exec_module 的次数，不量墙钟或 CPU，机器慢不重试、负载高也不影响结果。
ONCE_MODULES = ("i18n.py", "fsio.py", "wfpath.py", "tz.py", "permcaps.py")

PROBE = r"""import collections, importlib.util, json, os, sys
counts = collections.Counter()
original = importlib.util.spec_from_file_location

def counting_spec(name, path, *args, **kw):
    spec = original(name, path, *args, **kw)
    if spec is not None and spec.loader is not None and str(path).endswith('.py'):
        loader = spec.loader
        real = os.path.realpath(path)
        class CountingLoader:
            def exec_module(self, module):
                counts[real] += 1
                return loader.exec_module(module)
            def __getattr__(self, item):
                return getattr(loader, item)
        spec.loader = CountingLoader()
    return spec

importlib.util.spec_from_file_location = counting_spec
spec = counting_spec('bridge_budget_probe', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(json.dumps({os.path.basename(path): count for path, count in counts.items()}, sort_keys=True))
"""


# 跑起来那一段：sitecustomize 经 PYTHONPATH 装进服务、钩子、假模型每一个 Python 进程，每执行一次模块源文件就往同一个日志追加一行（进程号、真实路径）。
SITECUSTOMIZE = r"""import importlib.machinery, importlib.util, os, sys
_here = os.path.dirname(os.path.abspath(__file__))
_rest = importlib.machinery.PathFinder.find_spec('sitecustomize', [p for p in sys.path if p != _here])
if _rest is not None:   # 这个文件排在最前面会盖住发行版自带的那份（Debian 系靠它把 dist-packages 加进 sys.path）：照常把它也跑了
    _own = importlib.util.module_from_spec(_rest); _rest.loader.exec_module(_own)
_log = os.environ.get('YB_BUDGET_LOG')
if _log:
    _spec_from_file_location = importlib.util.spec_from_file_location

    def _counting(name, path, *args, **kw):
        spec = _spec_from_file_location(name, path, *args, **kw)
        if spec is not None and spec.loader is not None and str(path).endswith('.py'):
            loader, real = spec.loader, os.path.realpath(path)

            class CountingLoader:
                def exec_module(self, module):
                    with open(_log, 'a', encoding='utf-8') as f: f.write('%d\t%s\n' % (os.getpid(), real))
                    return loader.exec_module(module)

                def __getattr__(self, item):
                    return getattr(loader, item)
            spec.loader = CountingLoader()
        return spec
    importlib.util.spec_from_file_location = _counting
"""

# 干净子进程里的驾驶人：现成夹具起服务（test_accept_flow.Inst：假 IM、假模型，建好就是起了），等启动时的后台线程收完，
# 主人私聊说一句话，聊天轮换回真的调用链（真起模型进程），等它把这次调用记下来。
RUN = r"""import json, os, sys, time, unittest
sys.path.insert(0, sys.argv[1])
import test_accept_flow as A


class Harness(unittest.TestCase):
    def runTest(self): pass


t, e, inst, error = Harness(), None, '', ''
try:
    e = A.Inst(t)
    inst = str(e.inst)
    e.b.stream_claude = e.real_stream
    e.finish_threads()
    e.b.dispatch(e.ev('你好'))
    deadline = time.time() + 45
    while time.time() < deadline and not list(e.fake_state.glob('call*.json')):
        e.b.delivery_tick(); e.drain(); time.sleep(0.05)
    e.finish_threads()
    error = '' if list(e.fake_state.glob('call*.json')) else '模型进程没被叫起来；主人收到：' + repr([x[2] for x in e.sent if x[0] == 'reply'][-3:]) + '；流：' + repr(e.streams[-1:] if e.streams else [])
except Exception as ex:
    error = '%s: %s' % (type(ex).__name__, ex)
finally:
    try: t.doCleanups()
    except Exception as ex: error = error or '收尾失败 %s: %s' % (type(ex).__name__, ex)
print(json.dumps({'pid': os.getpid(), 'inst': inst, 'error': error}))
"""


class ImportBudgetTest(unittest.TestCase):
    def test_shared_modules_execute_once_when_bridge_imports(self):
        """干净子进程 import bridge：共享地基模块按真实源文件只执行一次；这个判据是确定性的，不随验收机负载波动。"""
        with tempfile.TemporaryDirectory() as td:
            inst = Path(td) / "inst"
            inst.mkdir()
            cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
            cfg.update(name="测试助理", owner_name="小王", owner_open_id="ou_owner", bot_open_id="ou_bot",
                       workdir=td, prime=False, timezone="Asia/Shanghai")
            cfg["channels"]["wecom"]["enabled"] = False
            cfg["ambient"]["enabled"] = False
            (inst / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(inst), "--no-npm"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

            r = subprocess.run([sys.executable, "-c", PROBE, str(inst / "bridge.py")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            counts = json.loads(r.stdout)
            for name in ONCE_MODULES:
                self.assertEqual(counts.get(name, 0), 1, f"{name} 在 import bridge 时执行了 {counts.get(name, 0)} 次；全部计数：{counts}")


    def test_shared_modules_execute_once_after_first_private_dispatch(self):
        """跑起来：干净子进程用现成夹具起服务，主人私聊一轮到模型进程起来；主进程和每个任务侧进程里，共享模块按真实源文件各只执行一次。"""
        with tempfile.TemporaryDirectory() as td:
            site, log = Path(td) / "site", Path(td) / "exec.log"
            site.mkdir()
            (site / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
            env = dict(os.environ, YB_BUDGET_LOG=str(log))
            env["PYTHONPATH"] = str(site) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            r = subprocess.run([sys.executable, "-c", RUN, str(ROOT / "tests")], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            main = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertFalse(main["error"], f"驾驶人没走完：{main['error']}")
            root = os.path.realpath(main["inst"]) + os.sep
            per_pid = collections.defaultdict(collections.Counter)
            for line in log.read_text(encoding="utf-8").splitlines():
                pid, _, real = line.partition("\t")
                if real.startswith(root): per_pid[int(pid)][os.path.basename(real)] += 1
            for pid, counts in sorted(per_pid.items()):
                for name in ONCE_MODULES:
                    self.assertLessEqual(counts.get(name, 0), 1, f"进程 {pid} 里 {name} 执行了 {counts.get(name, 0)} 次；各进程计数：{dict(per_pid)}")
            for name in ONCE_MODULES:
                self.assertEqual(per_pid[main["pid"]].get(name, 0), 1, f"主进程里 {name} 没执行；各进程计数：{dict(per_pid)}")
            self.assertTrue(any(pid != main["pid"] for pid in per_pid), f"模型进程没经实例的模块起来；各进程计数：{dict(per_pid)}")


    def test_shared_modules_are_not_shared_across_instances(self):
        """同一进程里先后起两个实例（一英一中）：各自的 i18n.language() 和读到的 config.json 各是各的；第一个实例删掉后第二个照常。
        第二个实例的 i18n.py 做成第一个实例那份文件的硬链接：两个目录项、同一个 inode，修改时间和大小也相同——前一个实例删掉后 inode 被新文件接着用就是这个形态。
        缓存键只认设备号、inode、修改时间、大小时，第二个实例会接着用第一个实例留下的词表模块，读的是第一个实例的 config.json（那个实例删掉后报 FileNotFoundError）。"""
        sys.path.insert(0, str(ROOT / "tests"))
        import test_accept_flow as A
        class Harness(unittest.TestCase):
            def runTest(self): pass
        first, second = Harness(), Harness()
        self.addCleanup(second.doCleanups); self.addCleanup(first.doCleanups)
        def make(test, lang, name, before_start=None):
            def patch(cfg): cfg.update(language=lang, name=name)
            return A.Inst(test, cfg_patch=patch, lead=False, before_start=before_start)
        one = make(first, "en", "English Bot")
        def same_inode(e):   # 第二个实例 releases/ 里的 i18n.py 换成第一个实例那份文件的硬链接
            real = (e.inst / "i18n.py").resolve(); link = real.with_name(real.name + ".same-inode")
            os.link(str((one.inst / "i18n.py").resolve()), link); os.replace(link, real)
        two = make(second, "zh", "中文助理", before_start=same_inode)
        self.assertEqual(os.stat(two.inst / "i18n.py").st_ino, os.stat(one.inst / "i18n.py").st_ino, "夹具前提不成立：两个实例的词表不是同一个 inode")
        self.assertEqual(os.stat(two.inst / "i18n.py").st_mtime_ns, os.stat(one.inst / "i18n.py").st_mtime_ns, "夹具前提不成立：两个实例词表的修改时间不同")
        def words(e): return (e.b.tasks.i18n, e.b.tasks._mod("team").i18n)   # tasks、team 各自拿到的词表
        def own(mods, inst, lang, name):   # 每份词表都认自己实例的目录、读自己实例的 config.json
            for i18n in mods:
                self.assertEqual(i18n.language(), lang)
                self.assertEqual(i18n.load_config()["name"], name)
                self.assertEqual(Path(os.path.dirname(os.path.abspath(i18n.__file__))), Path(inst))
        own(words(one), one.inst, "en", "English Bot"); two_words = words(two); own(two_words, two.inst, "zh", "中文助理")
        first.doCleanups()
        self.assertFalse((one.inst / "config.json").exists())
        own(two_words, two.inst, "zh", "中文助理")


if __name__ == "__main__":
    unittest.main()
