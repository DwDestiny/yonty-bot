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
        rows = [r for r in MAN if r.get("cmd") == "bwrap"]
        self.assertIn("apt install bubblewrap", U.deps_text(rows, distro="debian"))
        self.assertIn("dnf install bubblewrap", U.deps_text(rows, distro="rocky"))
        self.assertNotIn("apt install bubblewrap", U.deps_text(rows, distro="rocky"))


class Status(unittest.TestCase):
    def test_status_lists_missing(self):
        e = A.Inst(self)
        e.b.upg.missing_deps = lambda man, cfg, *a: [r for r in man if r.get("cmd") == "bwrap"]
        self.assertIn("缺系统依赖：bwrap", e.b.status_text(e.ev("/status")))


class GatewayDeps(unittest.TestCase):
    def break_one_gateway_dep(self, e):
        d = e.inst / 'channels' / 'feishu_gateway'
        lock = json.loads((d / 'package-lock.json').read_text(encoding='utf-8'))
        victim = next(k for k in lock.get('packages', {}) if k.startswith('node_modules/'))
        (d / victim / 'package.json').unlink()

    def test_missing_gateway_deps_are_healthcheck_notes_not_todo_items(self):
        """共享网关缺依赖会退回 lark-cli，消息收发仍可用：不进 /todo；启动体检提示补哪里。"""
        e = A.Inst(self); b = e.b
        self.break_one_gateway_dep(e)
        missing = b.feishu_gateway_missing()
        self.assertIn('feishu-gateway-deps', [r['cmd'] for r in missing])
        self.assertFalse(any('feishu-gateway-deps' in x for x in b.need_list()), '可选增强退得回去，不算要主人处理的系统依赖')
        self.assertNotIn('feishu-gateway-deps', b.status_text(e.ev('/status')))
        said = []
        old_say = b.owner_say
        b.owner_say = lambda text, *a, **kw: said.append(text) or True
        try:
            b.startup_check()
            self.assertEqual(1, len([x for x in said if '飞书共享网关的依赖没齐' in x]))
            self.assertIn('feishu-gateway-deps', said[-1]); self.assertIn('退回 lark-cli', said[-1])
            b.startup_check()
            self.assertEqual(1, len([x for x in said if '飞书共享网关的依赖没齐' in x]), '同一条体检提示不重复私聊')
        finally:
            b.owner_say = old_say

    def test_node_17_is_reported_as_missing_gateway_node(self):
        """依赖核的是 feishu_gateway_node()：node 17 不是“有 node”，体检/禁用退回后的待办都要说出 node。"""
        e = A.Inst(self); b = e.b
        node17 = e.bin / 'node17'
        node17.write_text('#!/bin/sh\necho v17.19.0\n', encoding='utf-8')
        node17.chmod(0o755)
        real_exe = b.tasks.agents._exe
        try:
            b.feishu_gw_node_cache = {}
            b.tasks.agents._exe = lambda n, real=real_exe: str(node17) if n == 'node' else real(n)
            self.assertIn('node', [r['cmd'] for r in b.feishu_gateway_missing()])
            self.assertFalse(any('node' in x for x in b.need_list()), '能退回 lark-cli 时仍不进 /todo')
            status = b.status_text(e.ev('/status'))
            self.assertNotIn('缺系统依赖：node', status)
            self.assertIn('飞书共享网关没启用', status); self.assertIn('node', status)
            said = []
            old_say = b.owner_say
            b.owner_say = lambda text, *a, **kw: said.append(text) or True
            try:
                b.startup_check()
                hits = [x for x in said if '飞书共享网关的依赖没齐' in x]
                self.assertEqual(1, len(hits)); self.assertIn('node', hits[0])
            finally:
                b.owner_say = old_say
            b.CHANNELS['feishu']['gateway_fallback'] = False
            try:
                self.assertIn('node', [r['cmd'] for r in b.deps_missing()])
                self.assertIn('缺系统依赖：node', b.status_text(e.ev('/status')))
            finally:
                b.CHANNELS['feishu'].pop('gateway_fallback', None)
        finally:
            b.tasks.agents._exe = real_exe

    def test_gateway_deps_are_not_reported_when_gateway_transport_is_not_selected(self):
        e = A.Inst(self); b = e.b
        self.break_one_gateway_dep(e)
        b.CHANNELS['feishu']['transport'] = 'lark-cli'
        try:
            self.assertEqual([], b.feishu_gateway_missing(), '明确选旧传输时，网关依赖跟这个实例无关')
        finally:
            b.CHANNELS['feishu'].pop('transport', None)


    def test_gateway_deps_are_todo_when_fallback_is_explicitly_disabled(self):
        e = A.Inst(self); b = e.b
        self.break_one_gateway_dep(e)
        b.CHANNELS['feishu']['gateway_fallback'] = False
        try:
            self.assertIn('feishu-gateway-deps', [r['cmd'] for r in b.deps_missing()], '关掉退回后，缺网关依赖会让命令失败')
            self.assertTrue(any('feishu-gateway-deps' in x for x in b.need_list()))
        finally:
            b.CHANNELS['feishu'].pop('gateway_fallback', None)


if __name__ == "__main__":
    unittest.main()
