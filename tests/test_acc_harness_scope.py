"""验收：权限跟着负责人走，不按智能体（harness）划分。

Input: 仓库现成的假实例、假的 IM 事件和假的智能体程序；不连真 IM、不调真智能体
Output: 按约定逐条写行为场景；实现没合进主干时这些场景应当红，且红因对得上约定
Pos: tests/ 下的验收测试。只看约定，不看实现分支；负责人实现时不要改这里

约定：
1. 能不能接成员、接活只看能力边界；config.json 里按智能体写的 repos/roles 不再参与判断。
2. 读写范围照负责人（成员）本人已批准的范围；不是成员的活仍照任务自己的仓库和沙箱边界。
3. 升级时按智能体写的 repos/roles 静默失效并从 config.json 删掉，回执说明一句；devin cloud.repos 不是权限名单，要留住。
4. /agents、/model、换智能体和派活的回执、拒绝原因不再出现“试点”“不在可用范围”这类按 harness 划权限的说法；拒绝只说能力原因。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_ops_cmds_b as OB  # noqa: E402
import bases as TB  # noqa: E402
from test_acc_agent_discover import AGY_MODELS, FAKE  # noqa: E402

AGY_MODEL = "gemini-4-neon-high"
SCOPE_RECEIPT = "按智能体划的仓库、角色名单已停用，权限跟成员走"


class HarnessScope(OC.Harness):
    """按 harness 写的 repos/roles 不应再决定接不接；成员范围和升级迁移照旧。"""

    def run_cmd(self, args, stdin="", **env):
        r = subprocess.run([sys.executable, str(self.e.inst / "tasks.py"), *args], input=stdin, capture_output=True, text=True,
                           env=self.e.clean_env(**env), timeout=60)
        self.outs.append(r)
        return r

    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix="yb-fake-hscope-"))
        self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for n in ("agy", "devin"):
            p = self.fdir / n
            p.write_text(FAKE % {"py": sys.executable, "dir": str(self.fdir)}, encoding="utf-8")
            p.chmod(0o755)
        (self.fdir / "agy.models").write_text(AGY_MODELS, encoding="utf-8")
        new_path = str(self.fdir) + os.pathsep + os.environ["PATH"]
        old = os.environ["PATH"]
        os.environ["PATH"] = new_path
        self.addCleanup(lambda: os.environ.__setitem__("PATH", old))
        self.e.env["PATH"] = new_path
        hit = shutil.which("claude", path=self.e.env["PATH"])
        self.assertEqual(os.path.realpath(hit or ""), os.path.realpath(self.e.bin / "claude"), "PATH 混进了真的 claude")
        self.other = self.e.work / "other-repo"
        self.other.mkdir(exist_ok=True)
        self.set_agents({})

    # ---- 夹具 ----
    def set_tasks(self, **kv):
        p = self.e.inst / "config.json"
        cfg = json.loads(p.read_text(encoding="utf-8"))
        for k, v in kv.items():
            if v is None:
                cfg["tasks"].pop(k, None)
                self.t.T.pop(k, None)
            else:
                cfg["tasks"][k] = json.loads(json.dumps(v))
                self.t.T[k] = json.loads(json.dumps(v))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def set_agents(self, agents):
        self.set_tasks(agents=agents)

    def configure_agy(self, repos=(), roles=()):
        one = {"bin": str(self.fdir / "agy"), "model": AGY_MODEL, "max_min": 60}
        if repos is not None: one["repos"] = list(repos)
        if roles is not None: one["roles"] = list(roles)
        self.set_agents({"agy": one})
        self.set_tasks(agents_order=["agy", "claude"])
        self.cmd("/agents refresh")

    def cmd(self, text, **kw):
        ev = self.e.ev(text, **kw)
        n = len(self.e.sent)
        self.b.dispatch(ev)
        self.e.drain()
        return "\n".join(c for a, mid, c in self.e.sent[n:] if a == "reply" and mid == ev["message_id"])

    def say_cmd(self, args, stdin="做\n已核实: 读过\n边界: 无\n验收: true\n交回: 输出"):
        lead = self.e.lead_task() or self.e.wake_lead()
        self.b.grant(os.getpid(), {"task": lead["id"]})
        try: r = self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())
        return r.stdout + r.stderr

    def op(self, args, stdin=""):
        out = self.say_cmd(args, stdin)
        lines = [x for x in out.splitlines() if x.strip()]
        rec = {}
        if lines:
            try: rec = json.loads(lines[-1])
            except ValueError: rec = {}
        return rec, out

    def agents_op(self, *args):
        return self.op(["agents", "--do", *args])

    def plan(self, name="修"):
        rec, out = self.op(*OB.plan(name))
        self.assertTrue(rec.get("ok"), out)

    def dispatch(self, title="主", *extra):
        return self.op(*OB.dispatch(self.e.repo, title, extra=extra))

    # ---- 约定 1：能力边界之外，不按智能体的 repos/roles 划 ----
    def test_default_and_choose_ignore_agent_repo_list(self):
        """任务池选 agy 时，config 里给它写的别的仓库不再让它落选。"""
        self.configure_agy(repos=[str(self.other)], roles=["开发"])
        rec, out = self.agents_op("default", "--purpose", "task_run", "--repo", "proj")
        self.assertTrue(rec.get("ok"), out)
        self.assertEqual(rec.get("agent"), "agy", out)
        rec, out = self.agents_op("choose", "--prefer", "agy", "--fallback", "claude", "--repo", "proj")
        self.assertTrue(rec.get("ok"), out)
        self.assertEqual(rec.get("agent"), "agy", out)
        self.assertNotIn("not_in_repo", json.dumps(rec, ensure_ascii=False))

    def test_member_switch_ignores_agent_scope_and_keeps_member_scope(self):
        """成员换 agy 不看 agy 自己的 repos/roles；换完，成员已经批准的读写范围原样留着。"""
        self.configure_agy(repos=[str(self.other)], roles=["评审"])
        shared = self.e.work / "shared"
        shared.mkdir()
        rec, out = self.op(["member", "--do", "add", "--name", "小权", "--repo", str(self.e.repo), "--intro", "测", "--objective", "测"])
        self.assertTrue(rec.get("ok"), out)
        rec, out = self.op(["member", "--do", "set", "--name", "小权", "--read", str(shared), "--why", "要读共享目录"])
        self.assertTrue(rec.get("ok"), out)
        self.assertIn("批了", self.cmd("/approve m1"))
        before = deepcopy(TB.member(self.t, "小权").get("perms"))
        self.assertIn(str(shared), json.dumps(before, ensure_ascii=False))
        rec, out = self.op(["member", "--do", "set", "--name", "小权", "--agent", "agy"])
        self.assertTrue(rec.get("ok"), out)
        after = TB.member(self.t, "小权")
        self.assertEqual(after.get("agent"), "agy", out)
        self.assertEqual(after.get("perms"), before)

    def test_dispatch_explicit_agent_ignores_agent_repo_list(self):
        """点名 agy 接活时，它配置的仓库名单只写别的仓库也不拦。"""
        self.configure_agy(repos=[str(self.other)], roles=["开发"])
        self.plan()
        rec, out = self.dispatch("主", "--agent", "agy")
        self.assertTrue(rec.get("ok"), out)
        t = self.by("主")
        self.assertEqual(t.get("agent"), "agy", out)

    def test_dispatch_explicit_agent_ignores_agent_role_list(self):
        """点名 zcode 接开发活时，它配置的角色名单不含开发也不拦。"""
        zprog = self.fdir / "zcode-fake"
        zprog.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        zprog.chmod(0o755)
        self.set_agents({"zcode": {"cmd": [sys.executable, str(zprog)], "model": "glm-test", "repos": ["*"], "roles": ["评审"]}})
        body = "先定底座\n任务:\n- 负责人活 | src |\n- 零件 | src/x | | 独立：互不相干\n"
        rec, out = self.op(*OB.plan(body=body))
        self.assertTrue(rec.get("ok"), out)
        text = (f"[派活]\n仓库: {self.e.repo}\n方案: 修\n标题: 零件\n文件: src/x\n角色: 开发\n验证: true\n智能体: zcode\n"
                "任务书:\n做\n已核实: 读过代码\n边界: 空、失败照旧\n验收: true\n交回: 输出\n[/派活]\n")
        ev = dict(self.e.ev("做", sender=A.MATE, chat="oc_g", chat_type="group"), proj="proj")
        out = self.b.task_directive(ev, text)
        ts = [x for x in self.new() if x["title"] == "零件"]
        self.assertTrue(ts, out)
        self.assertEqual(ts[-1].get("agent"), "zcode", out)

    # ---- 约定 4：回执和拒绝原因不按 harness 划权限 ----
    def test_receipts_have_no_trial_or_agent_scope_wording(self):
        """/agents、/model、成员换智能体和派活的回执不再说“试点”或“不在可用范围”；能力不够只讲能力原因。"""
        self.configure_agy(repos=[str(self.other)], roles=["评审"])
        texts = [self.cmd("/agents")]
        texts.append(self.cmd("/model 主控 agy"))
        texts.append(self.cmd(f"/model 负责人 agy {AGY_MODEL}"))
        rec, out = self.op(["member", "--do", "set", "--name", "负责人", "--agent", "agy"])
        texts.append(out)
        self.plan()
        rec, out = self.dispatch("主", "--agent", "agy")
        texts.append(out)
        (self.fdir / "agy").unlink()
        capability = self.cmd("/model 主控 agy")
        self.assertIn("没装", capability)
        texts.append(capability)
        for text in texts:
            self.assertNotIn("试点", text)
            self.assertNotIn("可用范围", text)
            self.assertNotIn("allowed range", text)
            self.assertNotIn("not_in_repo", text)

    # ---- 约定 3：升级迁移 ----
    def test_upgrade_drops_agent_repos_roles_and_keeps_cloud_repos(self):
        """升级把每家智能体顶层的 repos/roles 从 config.json 删掉；其他字节不动，devin cloud.repos 留住，回执说明一句。"""
        cfg_path = self.e.inst / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for one in (cfg.get("tasks", {}).get("agents") or {}).values():
            if isinstance(one, dict):
                one.pop("repos", None)
                one.pop("roles", None)
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        base = cfg_path.read_text(encoding="utf-8")

        marker = '"agents": {'
        self.assertIn(marker, base)
        agy_old = {
            "bin": str(self.fdir / "agy"), "model": AGY_MODEL, "max_min": 60,
            "repos": [str(self.other)], "roles": ["评审"],
        }
        devin_old = {
            "bin": str(self.fdir / "agy"), "model": "swe-2-high",
            "cloud": {"on": True, "repos": ["owner/proj"]},
            "repos": [str(self.other)], "roles": ["评审"],
        }
        agy_new = {k: v for k, v in agy_old.items() if k not in ("repos", "roles")}
        devin_new = {k: v for k, v in devin_old.items() if k not in ("repos", "roles")}

        def insert_into(src, agy, devin):
            body = ('"agy": ' + json.dumps(agy, ensure_ascii=False) + ", "
                    + '"devin": ' + json.dumps(devin, ensure_ascii=False))
            rest = src.split(marker, 1)[1].lstrip()
            return src.replace(marker, marker + body + ("" if rest.startswith("}") else ", "), 1)

        old_cfg = insert_into(base, agy_old, devin_old)
        want_cfg = insert_into(base, agy_new, devin_new)
        self.assertNotEqual(old_cfg, want_cfg)
        cfg_path.write_text(old_cfg, encoding="utf-8")

        r = subprocess.run(
            [sys.executable, str(A.ROOT / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"],
            capture_output=True, text=True, env=self.e.env, timeout=180,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.b.migrate_start()

        self.b.save(self.b.UPGRADE_FILE, {
            "status": "done", "from": "old", "to": "new", "commit": "abc",
            "origin": {"channel": "feishu", "chat_id": "oc_p", "chat_type": "p2p", "message_id": "om_up", "sender_id": A.OWNER},
            "requested": time.time(), "updated": time.time(),
        })
        sent_before = len(self.e.sent)
        self.b.upgrade_tick()
        self.e.drain()
        owner_text = "\n".join(x[2] for x in self.e.sent[sent_before:] if x[0] == "reply")
        receipt = r.stdout + r.stderr + "\n" + owner_text
        self.assertIn(SCOPE_RECEIPT, receipt)

        got_cfg = cfg_path.read_text(encoding="utf-8")
        self.assertEqual(got_cfg, want_cfg)
        got = json.loads(got_cfg)
        agents = got["tasks"]["agents"]
        self.assertEqual(agents["devin"]["cloud"]["repos"], ["owner/proj"])
        for name in ("agy", "devin"):
            self.assertNotIn("repos", agents[name])
            self.assertNotIn("roles", agents[name])


if __name__ == "__main__":
    unittest.main()
