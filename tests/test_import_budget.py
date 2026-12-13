"""服务主模块的导入初始化预算：bridge 及其拉起的模块在干净子进程里加载，共享模块不许重复执行。

Input:  scaffold 生成的临时实例；每个测量进程只执行一次 bridge.py 的按路径加载
Output: unittest 结果
Pos:    tests/ 下的行为预算测试，不连 IM、不连真智能体
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 这些是同实例里的共享地基模块：词表、状态写入口、安全路径、时区和能力词表执行一次后按路径+文件状态缓存。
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


if __name__ == "__main__":
    unittest.main()
