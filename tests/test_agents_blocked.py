"""本机 CLI 策略禁用（YCP_BLOCKED_HARNESSES / config.json 的 agents.blocked、tasks.agents.blocked）的前置短路行为测试。

Input:  临时 HOME 里的假 Claude 设置文件、假 CLI 与指向它的软链；仓库里的 app/agents.py、app/updates.py、app/agent_updates.py
Output: unittest 结果
Pos:    #385 的护栏测试：命中禁用列表的一条都不起子进程、不读 ~/.<cli>，画像/清单/版本/登录/用量一致说 policy_blocked；没禁用的零误拦。

禁用时看得见的事实只有两条：子进程调用记录为空，以及没有打开过 ~/.claude 下的文件。
"""
import builtins
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"


def load(path):
    """按路径加载一个模块（同一进程里可能有别的实例，不吃 sys.modules）。"""
    name = "yb_test_blocked_" + uuid.uuid4().hex[:8]
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


class Inst:
    """实例的样子：读配置的那个 T（tasks.agents.blocked 就在这里）。"""
    def __init__(self, T): self.T = T


class Spies:
    """记录起了哪些子进程、打开过哪些文件。禁用时这两样都该是空的；真起了子进程当场断言失败。"""
    def __init__(self):
        self.spawns, self.opened = [], []
        self._open = builtins.open

    def open(self, path, *a, **k):
        self.opened.append(str(path))
        return self._open(path, *a, **k)

    def popen(self, argv, *a, **k):
        self.spawns.append(list(argv) if isinstance(argv, (tuple, list)) else [argv])
        raise AssertionError("本机策略禁用时起了子进程：" + repr(argv)[:160])

    def __enter__(self):
        self._p1, self._p2 = mock.patch("builtins.open", self.open), mock.patch.object(subprocess, "Popen", self.popen)
        self._p1.start(); self._p2.start(); return self

    def __exit__(self, *exc):
        self._p1.stop(); self._p2.stop(); return False


class BlockedHarnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="yb-blocked-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        with open(os.path.join(self.home, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"model": "claude-sonnet-4-6", "effort": "high"}, f)
        self.ag = load(APP / "agents.py")
        # 清单缓存写进临时目录：测试机若装了没禁用的 CLI，探测会写缓存，绝不能落到仓库 app/state/agents-models.json
        self.addCleanup(setattr, self.ag, "_cat_path", self.ag._cat_path)
        self.ag._cat_path = lambda: os.path.join(self.tmp, "agents-models.json")

    def env(self, **kw):
        """换一个 HOME 和（可选的）YCP_BLOCKED_HARNESSES。"""
        d = {"HOME": self.home}
        d.update(kw)
        return mock.patch.dict(os.environ, d)

    def no_home_read(self, spies):
        """禁用时不许碰 ~/.<cli> 下的文件。"""
        bad = [p for p in spies.opened if os.sep + ".claude" + os.sep in p]
        self.assertEqual([], bad, "禁用时读了 CLI 的配置目录")

    def load_au(self):
        """agent_updates.py 照服务进程的装配接上本测试的 agents 门面（app/bridge.py 把 tasks.agents 放进 adapters）：
        不然它自己另加载一份 agents.py，_cat_path 的打桩管不到，测试机装了没禁用的 CLI 时探测会把缓存写进仓库 app/state。"""
        au = load(APP / "agent_updates.py")
        au.adapters = self.ag
        return au

    # ---------- A1 ----------
    def test_env_and_config_short_circuit_zero_spawn_and_zero_home_read(self):
        """环境变量、agents.blocked（列表和逗号串）、tasks.agents.blocked 都要命中画像；环境变量这条还要把清单/版本/登录一起短路，零子进程、零读 ~/.claude。"""
        ag = self.ag
        configs = [("env", "claude"), ("agents", ["claude"]), ("agents", " agy , Claude "), ("tasks", ["claude"])]
        for where, value in configs:
            cfg = {"agents": {}, "tasks": {"agents": {}}}
            env = {}
            if where == "env": env = {"YCP_BLOCKED_HARNESSES": value}
            elif where == "tasks": cfg["tasks"]["agents"]["blocked"] = value
            else: cfg["agents"]["blocked"] = value
            want = "agy" if "agy" in str(value).lower() else "claude"
            with self.env(**env), Spies() as spies:
                info = ag.profile(Inst(cfg), want, probe=False)
                self.assertEqual("blocked", info["status"], f"{where}={value!r} 没拦住画像")
                self.assertEqual("policy_blocked", info["blockReason"])
                self.assertFalse(info["usable"] or info["installed"] or info["ready"])
                self.assertTrue(info["why"], "禁用时要有一句给人看的原因")
                self.assertTrue(ag.is_blocked_harness(want, cfg) if where != "env" else ag.is_blocked_harness(want))
                self.assertEqual([], spies.spawns)
                self.no_home_read(spies)
        with self.env(YCP_BLOCKED_HARNESSES="claude"), Spies() as spies:
            self.assertIn("claude", ag.blocked_harnesses())
            self.assertEqual(("", ""), ag.implicit_model_effort("claude"))
            self.assertEqual({"supported": False, "ok": False, "blocked": True, "blockReason": "policy_blocked", "models": [], "efforts": []},
                             ag._catalog_entry("claude", ag.AGENTS["claude"], {}, True))
            rc, out, tail, truncated, no_start = ag._cli_meta(["claude", "--version"])
            self.assertEqual(("policy_blocked", ""), no_start)
            self.assertEqual((1, "", False), (rc, out, truncated))
            self.assertTrue(tail, "没问成要带上原因原文")
            login, text, why = ag.auth_probe(["claude", "auth", "status"])
            self.assertEqual((None, ""), (login, text))
            self.assertTrue(why, "登录探测也要说清楚")
            self.assertEqual([], spies.spawns)
            self.no_home_read(spies)

    # ---------- A1（返工 6.9.0 / #385）----------
    def test_config_only_without_env_blocks_cli_meta_implicit_updates_and_decide(self):
        """零 env、只在实例 config.json 写 agents.blocked（不经 YCP_BLOCKED_HARNESSES）：底层入口全链路前置短路。
        _cli_meta、auth_probe、implicit_model_effort、agent_updates.installed（单家 conf）、decide.haiku（decide 那一段）都不起子进程、
        不读 ~/.claude；profile 的键和正常分支齐平；同一份配置下 agy/devin/pi/zcode 零误拦。FCB_CONFIG 和同目录 config.json 两条来源都认。"""
        ag = self.ag
        inst = os.path.join(self.tmp, "inst"); os.makedirs(inst)
        path = os.path.join(inst, "config.json")
        au, dec = self.load_au(), load(APP / "decide.py")
        dec.agents = ag   # 服务进程里由 bridge 放进 decide；这里照真实装配放进去
        normal_keys = set(ag.profile({}, "pi", probe=False, bootstrap=False))   # 正常分支的键集合
        shapes = [("agents", {"agents": {"blocked": ["claude"]}}),
                  ("tasks.agents", {"agents": {}, "tasks": {"agents": {"blocked": ["claude"]}}})]
        for where, cfg in shapes:
            with open(path, "w", encoding="utf-8") as f: json.dump(cfg, f)
            with self.env(FCB_CONFIG=path), Spies() as spies:
                os.environ.pop("YCP_BLOCKED_HARNESSES", None)
                # 先立基线：下面这些入口对 claude 必须零子进程、零读 ~/.claude
                self.assertIn("claude", ag.blocked_harnesses(), f"{where}：实例配置里的禁用名要认")
                self.assertEqual([], spies.spawns, f"{where}：查禁用名前后零子进程")
                self.no_home_read(spies)
                rc, out, tail, truncated, no_start = ag._cli_meta(["claude", "--version"])
                self.assertEqual(("policy_blocked", ""), no_start, f"{where}：查版本不该起子进程")
                self.assertEqual((1, "", False), (rc, out, truncated))
                self.assertTrue(tail, "没问成要带上原因原文")
                login, text, why = ag.auth_probe(["claude", "auth", "status"], timeout=1)
                self.assertEqual((None, ""), (login, text), f"{where}：登录探测不该起子进程")
                self.assertTrue(why, "登录探测也要说清楚")
                self.assertEqual(("", ""), ag.implicit_model_effort("claude"), f"{where}：不该去读 ~/.claude")
                info = ag.profile(None, "claude", probe=False)   # src 没给：只能靠实例 config.json 兜底
                self.assertEqual("blocked", info["status"], f"{where}：画像要拦住")
                self.assertEqual("policy_blocked", info["blockReason"])
                self.assertTrue(normal_keys <= set(info), f"{where}：禁用时的键要和正常分支齐平，缺 {sorted(normal_keys - set(info))}")
                self.assertFalse(info["usable"] or info["installed"] or info["ready"] or info["discovered"])
                self.assertEqual(([], "", "", False, False, ""), (info["models"], info["model"], info["paused"], info["config_error"], info["disabled"], info["program"]))
                self.assertEqual(ag._blocked_entry(), info["catalog"])
                self.assertEqual("", au.installed("claude", {}), f"{where}：单家 conf 也要拦住查版本")
                with self.assertRaises(dec.KeyMissing) as cm:
                    dec.haiku("ambient", {"text": "hi"}, {}, {"enabled": True, "backend": "haiku"})
                self.assertEqual("policy_blocked", cm.exception.info.get("why"), f"{where}：haiku 后端要按禁用拒绝")
                # 走到 au.configured 之前：_cli_meta、auth_probe、implicit_model_effort、profile(claude)、au.installed、decide.haiku 全程零子进程、零读 ~/.claude
                self.assertEqual([], spies.spawns, f"{where}：走到 au.configured 之前零子进程")
                self.no_home_read(spies)
                # au.configured 会对没禁用的家做发现（装了 agy/devin 的测试机会起它们的只读命令），所以不要求这里零子进程；
                # 但被禁的 claude 一条子进程都不许有，也不许读 ~/.claude。
                self.assertNotIn("claude", au.configured({}), f"{where}：禁用的不进可更新清单")
                for n in ("agy", "devin", "pi", "zcode"):
                    self.assertFalse(ag.is_blocked_harness(n), f"{where}：只禁 claude 时 {n} 不许被拦")
                    self.assertNotEqual("blocked", ag.profile(None, n, probe=False, bootstrap=False)["status"])
                self.assertEqual([], [s for s in spies.spawns if s and "claude" in os.path.basename(str(s[0]))],
                                 f"{where}：被禁的 claude 不许起子进程")
                self.no_home_read(spies)
        # tasks_conf（只有 agents 键、没有 tasks 键）也要补读实例配置：/agents 与 /agents use 不能放行被禁的 claude
        cfg = {"agents": {"blocked": ["claude"]}, "tasks": {"enabled": True, "agents": {"claude": {}}}}
        with open(path, "w", encoding="utf-8") as f: json.dump(cfg, f)
        with self.env(FCB_CONFIG=path), Spies() as spies:
            os.environ.pop("YCP_BLOCKED_HARNESSES", None)
            tasks_conf = cfg["tasks"]
            info = ag.profile(tasks_conf, "claude", probe=False, bootstrap=False)
            self.assertEqual("blocked", info["status"], "tasks_conf 也要补读实例配置的 agents.blocked")
            self.assertIs(False, info.get("usable"))
            line = ag.default_line(tasks_conf)
            self.assertNotIn("claude", line.lower(), "tasks_conf 下缺省说明不能推 claude")
            self.assertNotIn("Claude Code", line, "tasks_conf 下缺省说明不能推 Claude Code")
            ok, msg = ag.set_owner_default(tasks_conf, "claude")
            self.assertFalse(ok, "被禁的 claude 不能设为缺省")
            self.assertIn(ag.tr("agents.policy_blocked", name="claude"), msg)
            self.assertIn("没保存", msg)
            self.assertNotEqual("claude", ag.owner_default_agent(), "拒绝时不许写入 default_agent")
            self.assertEqual([], spies.spawns)
            self.no_home_read(spies)
        # 没设 FCB_CONFIG 时读 agents.py 同目录的 config.json（实例根）
        with open(path, "w", encoding="utf-8") as f: json.dump({"agents": {"blocked": ["claude"]}}, f)
        with self.env(), mock.patch.object(ag, "__file__", os.path.join(inst, "agents.py")), Spies() as spies:
            os.environ.pop("FCB_CONFIG", None); os.environ.pop("YCP_BLOCKED_HARNESSES", None)
            self.assertIn("claude", ag.blocked_harnesses(), "同目录 config.json 也要认")
            self.assertEqual("policy_blocked", ag._cli_meta(["claude", "--version"])[4][0])
            self.assertEqual("blocked", ag.profile(None, "claude", probe=False)["status"])
            self.assertEqual([], spies.spawns)
            self.no_home_read(spies)

    # ---------- A2 ----------
    def test_symlink_realpath_and_updates_usage_blocked(self):
        """软链经 realpath 认出来的名字也算命中；updates、agent_updates、agy/devin 用量全都不起子进程。"""
        ag = self.ag
        bindir = os.path.join(self.tmp, "bin"); os.makedirs(bindir)
        real = os.path.join(bindir, "claude")
        with open(real, "w", encoding="utf-8") as f: f.write("#!/bin/sh\necho 9.9.9\n")
        os.chmod(real, 0o755)
        other = os.path.join(bindir, "zcode")
        with open(other, "w", encoding="utf-8") as f: f.write("#!/bin/sh\necho 1.2.3\n")
        os.chmod(other, 0o755)
        link = os.path.join(self.tmp, "my-agent-link")
        os.symlink(real, link)
        with self.env(YCP_BLOCKED_HARNESSES="claude, agy ,devin"), Spies() as spies:
            self.assertTrue(ag.is_blocked_harness(link), "软链 realpath 后的文件名要核")
            self.assertTrue(ag.is_blocked_harness("whatever", None, {"bin": link}))
            self.assertTrue(ag.is_blocked_harness("whatever", None, {"cmd": [link, "-p", "hi"]}))
            self.assertFalse(ag.is_blocked_harness(other), "没被禁的 CLI 不许误拦")
            self.assertFalse(ag.is_blocked_harness(os.path.join(bindir, "git")), "git 之类的不许误拦")
            self.assertFalse(ag.is_blocked_harness("python3"), "python3 不许误拦")
            with self.env(YCP_BLOCKED_HARNESSES="glm"):   # 别名规范化：写了别名就把它指向的那一家一起拦
                self.assertTrue(ag.is_blocked_harness("zcode"))
                self.assertTrue(ag.is_blocked_harness("glm"))
                self.assertFalse(ag.is_blocked_harness("claude"))
            up = load(APP / "updates.py")
            self.assertTrue(up.blocked_tool("claude"))
            self.assertEqual("", up.current("claude"), "禁用的查版本直接当没装，不跑 --version")
            self.assertFalse(up.blocked_tool("gh"))
            au = self.load_au()
            self.assertNotIn("claude", au.configured({}), "禁用的不进可更新清单")
            self.assertEqual("", au.installed("claude", {}))
            ok, why, pause = au.probe("claude", {}, {})
            self.assertEqual((False, False), (ok, pause))
            self.assertTrue(why, "自测也要说清楚拒绝原因")
            tk = types.SimpleNamespace(T={}, LANG="zh")
            out = ag.agy_usage(types.SimpleNamespace(name="agy", label="agy", conf={}), tk)
            self.assertEqual((False, []), (out["ok"], out["windows"]))
            self.assertTrue(out["note"], "用量查不了要写原因")
            out = ag.devin_usage(types.SimpleNamespace(name="devin", label="devin", conf={}), tk)
            self.assertEqual((False, []), (out["ok"], out["windows"]))
            self.assertTrue(out["note"])
            self.assertEqual([], spies.spawns)
            self.no_home_read(spies)

    # ---------- A2（返工 6.9.0 / #385：npm 软链 claude -> cli.js）----------
    def test_symlink_target_cli_js_blocked_by_link_basename(self):
        """npm 全局装的 ~/.local/bin/claude 是指向 .../cli.js 的软链：realpath 文件名是 cli.js，要按软链自身文件名认出 claude；没禁的软链 zcode -> cli.js 零误拦。"""
        ag = self.ag
        pkgdir = os.path.join(self.tmp, "pkg"); os.makedirs(pkgdir)
        cli = os.path.join(pkgdir, "cli.js")
        with open(cli, "w", encoding="utf-8") as f: f.write("#!/usr/bin/env node\nconsole.log('9.9.9')\n")
        os.chmod(cli, 0o755)
        bindir = os.path.join(self.tmp, "bin"); os.makedirs(bindir)
        claude_link = os.path.join(bindir, "claude")
        os.symlink(cli, claude_link)
        zcode_link = os.path.join(bindir, "zcode")
        os.symlink(cli, zcode_link)
        cfg = {"agents": {"blocked": ["claude"]}}
        for label, env, src in (("env", {"YCP_BLOCKED_HARNESSES": "claude"}, None), ("config", {"YCP_BLOCKED_HARNESSES": ""}, cfg)):
            with self.env(**env), Spies() as spies:
                self.assertTrue(ag.is_blocked_harness(claude_link, src), f"{label}: 软链自身文件名 claude 要拦（realpath 是 cli.js）")
                self.assertTrue(ag.is_blocked_harness("x", src, {"bin": claude_link}), f"{label}: 配置 bin 指到软链也要拦")
                self.assertTrue(ag.is_blocked_harness("x", src, {"cmd": [claude_link, "-p", "hi"]}), f"{label}: cmd 第一个词指到软链也要拦")
                self.assertFalse(ag.is_blocked_harness(zcode_link, src), f"{label}: 非禁软链 zcode -> cli.js 不许误拦")
                self.assertFalse(ag.is_blocked_harness(cli, src), f"{label}: 真实目标 cli.js 本身不靠猜名字拦")
                self.assertEqual([], spies.spawns)
                self.no_home_read(spies)

    # ---------- A3 ----------
    def test_unblocked_harnesses_still_work(self):
        """没设环境变量、配置也没写 blocked：5 家照旧画像、名字照旧能查、版本照旧能查；只禁 claude 时别家零误拦。"""
        ag = self.ag
        with self.env():
            os.environ.pop("YCP_BLOCKED_HARNESSES", None)
            self.assertEqual(set(), ag.blocked_harnesses())
            for n in ("claude", "agy", "devin", "pi", "zcode"):
                info = ag.profile(Inst({"agents": {}}), n, probe=False, bootstrap=False)
                self.assertNotEqual("blocked", info["status"], f"{n} 不该被拦")
                self.assertFalse(info.get("blockReason"))
                self.assertFalse(ag.is_blocked_harness(n))
                self.assertNotEqual("blocked", ag.profile({}, n, probe=False, bootstrap=False)["status"], f"{n} 空配置也不该被拦")
            self.assertEqual(("claude-sonnet-4-6", "high"), ag.implicit_model_effort("claude"), "两项都写在设置文件里：不用起 --version")
            self.assertFalse(ag._catalog_entry("claude", ag.AGENTS["claude"], {}, True, probe=False, bootstrap=False).get("blocked"))
            bindir = os.path.join(self.tmp, "path"); os.makedirs(bindir)
            sh = os.path.join(bindir, "claude")
            with open(sh, "w", encoding="utf-8") as f: f.write("#!/bin/sh\necho 9.9.9\n")
            os.chmod(sh, 0o755)
            old = os.environ.get("PATH", "")
            os.environ["PATH"] = bindir + os.pathsep + old
            try:
                up = load(APP / "updates.py")
                self.assertFalse(up.blocked_tool("claude"))
                self.assertEqual("9.9.9", up.current("claude"), "没禁用的照旧查得到版本")
            finally:
                os.environ["PATH"] = old
            self.assertIn("claude", self.load_au().configured({}), "没禁用的照旧在可更新清单里")
        with self.env(YCP_BLOCKED_HARNESSES="claude"), Spies() as spies:
            for n in ("agy", "devin", "pi", "zcode"):
                self.assertFalse(ag.is_blocked_harness(n), f"只禁 claude 时 {n} 不许被拦")
                self.assertNotEqual("blocked", ag.profile(Inst({"agents": {}}), n, probe=False, bootstrap=False)["status"])
                self.assertEqual(("", ""), ag.implicit_model_effort(n))
            self.assertEqual([], spies.spawns)


if __name__ == "__main__":
    unittest.main()
