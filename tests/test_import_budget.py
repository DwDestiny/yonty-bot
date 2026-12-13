"""服务主模块的导入 CPU 预算：bridge 及其拉起的模块在干净子进程里加载，不许退回重复初始化。

Input:  scaffold 生成的临时实例；每个测量进程只执行一次 bridge.py 的按路径加载
Output: unittest 结果
Pos:    tests/ 下的行为预算测试，不连 IM、不连真智能体
"""
import compileall
import json
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 改后本机预热实例 9 次干净子进程实测中位 0.219 秒 CPU；上限按任务书取实测 2 倍，留作防回退，不按机器快慢动态放宽。
CPU_LIMIT_S = 0.44

PROBE = """import time, importlib.util, sys
t = time.process_time()
spec = importlib.util.spec_from_file_location('bridge_budget_probe', sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
print(time.process_time() - t)
"""


class ImportBudgetTest(unittest.TestCase):
    def test_bridge_import_cpu_stays_under_budget(self):
        """干净子进程 import bridge 的 CPU 低于预算；先暖一遍 __pycache__，测的是服务重启时模块初始化的代价，不把第一次编译字节码算进去。"""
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
            self.assertTrue(compileall.compile_dir(str(inst / "current"), quiet=1), "预算夹具编译实例字节码失败")

            def once():
                r = subprocess.run([sys.executable, "-c", PROBE, str(inst / "bridge.py")], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                return float(r.stdout.strip())

            once()   # 预热实例内按软链路径才能命中的字节码；测量仍是每个干净子进程各自 import 一次
            samples = [once() for _ in range(3)]
            cpu = statistics.median(samples)
            self.assertLess(cpu, CPU_LIMIT_S,
                            f"bridge 干净子进程 import CPU 中位 {cpu:.3f}s（样本 {samples}），超过预算 {CPU_LIMIT_S:.2f}s")


if __name__ == "__main__":
    unittest.main()
