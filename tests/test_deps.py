"""系统依赖清单（#67）：/upgrade 前查新版本要的依赖，缺了不升；/status 列出缺的。

Input:  app/upgrade.py 的 missing_deps、app/deps.json；test_accept_flow.Inst 的临时实例
Output: unittest 结果
Pos:    tests/ 下的行为测试
"""
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app"
sp = importlib.util.spec_from_file_location("upg_t", APP / "upgrade.py"); U = importlib.util.module_from_spec(sp); sp.loader.exec_module(U)
MAN = json.loads((APP / "deps.json").read_text(encoding="utf-8"))


class Missing(unittest.TestCase):
    def test_manifest_has_bwrap(self):
        self.assertIn("bwrap", [r.get("cmd") for r in MAN])
        self.assertTrue(all(r.get("why") and r.get("install") for r in MAN))

    def test_missing_by_os_and_channel(self):
        none = lambda c: None
        got = [r["cmd"] for r in U.missing_deps(MAN, {}, none, "linux")]
        for agent in ("agy", "devin", "pi", "zcode"): self.assertNotIn(agent, got)   # 5.0 S8：清单里带 agent 的项没有 cmd，老版本的 upgrade.py 也不当必装的依赖
        self.assertTrue(all(r.get("agent") and not r.get("cmd") for r in MAN if r.get("agent")))
        self.assertIn("bwrap", got); self.assertIn("lark-cli", got)
        self.assertNotIn("bwrap", [r["cmd"] for r in U.missing_deps(MAN, {}, none, "darwin")])
        self.assertEqual(sorted(r["cmd"] for r in U.missing_deps(MAN, {}, none, "linux")), sorted(r["cmd"] for r in MAN if r.get("cmd") and r.get("os") != "darwin"), "没有 cmd 的项一个都不算缺")
        self.assertNotIn("lark-cli", [r["cmd"] for r in U.missing_deps(MAN, {"channels": {"feishu": {"enabled": False}}}, none, "linux")])
        for cfg in ({"channels": {"feishu": {"cards": True}}}, {"channels": {"feishu": {}}}, {"channels": {"wecom": {"enabled": True}}}, {"channels": {}}):
            self.assertIn("lark-cli", [r["cmd"] for r in U.missing_deps(MAN, cfg, none, "linux")], f"{cfg}：飞书的节在但没写 enabled（或整个没写），按飞书缺省开算，照旧报缺 lark-cli")
        self.assertEqual(U.missing_deps(MAN, {}, lambda c: "/usr/bin/" + c, "linux"), [])
        self.assertIn("apt install bubblewrap", U.deps_text([r for r in MAN if r.get("cmd") == "bwrap"]))


class Status(unittest.TestCase):
    def test_status_lists_missing(self):
        e = A.Inst(self)
        e.b.upg.missing_deps = lambda man, cfg, *a: [r for r in man if r.get("cmd") == "bwrap"]
        self.assertIn("缺系统依赖：bwrap", e.b.status_text(e.ev("/status")))


if __name__ == "__main__":
    unittest.main()
