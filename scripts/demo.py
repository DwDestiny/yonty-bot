#!/usr/bin/env python3
"""30 秒零配置本机交互演示：用临时实例真实驱动假 IM、路由、任务记录、审批闸门和复跑验证闸门。

Input:  命令行参数（--auto / --fast / --lang en|zh / --no-color）、仓库 app/ 代码、本机 git；
        交互模式还从标准输入读编号和 /help、/status、/tasks、/approve、/quit。
Output: 终端里的双语演示输出与结构化摘要；临时实例建在 tempfile.TemporaryDirectory(prefix="yb-demo-") 里，退出时自动清理；
        不读写用户家目录或任何真实实例，不连网、不需要 API Key 或 IM 凭据。
Pos:    scripts/ 下的开箱演示入口。通过 copies of app/ 加载真实 bridge/tasks 组件，假 IM 用 app/channels/fake.py；
        确定性演示桩只替代模型回答和外部平台，任务状态、权限扣留、/approve、/status、/tasks 与验证闸门都走真实代码。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
DEMO_OWNER = "demo-owner"
DEMO_BOT = "demo-bot"
DEMO_MATE = "demo-mate"
DEMO_CHAT = "demo_p"
DEMO_GROUP = "demo_group"


def load_manifest():
    p = ROOT / "scripts" / "scaffold_manifest.py"
    spec = importlib.util.spec_from_file_location("yb_demo_scaffold_manifest", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Style:
    """温和的 ANSI 高亮；无 TTY、NO_COLOR 或 --no-color 时输出纯文本。"""

    def __init__(self, enabled):
        self.enabled = bool(enabled)

    def _wrap(self, code, text):
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else str(text)

    def bold(self, text): return self._wrap("1", text)
    def cyan(self, text): return self._wrap("36", text)
    def green(self, text): return self._wrap("32", text)
    def yellow(self, text): return self._wrap("33", text)
    def red(self, text): return self._wrap("31", text)
    def dim(self, text): return self._wrap("2", text)


def default_lang():
    try:
        loc = locale.getlocale()[0] or os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    except Exception:
        loc = os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    return "zh" if str(loc).lower().startswith("zh") else "en"


def find_git():
    p = shutil.which("git")
    return os.path.realpath(p) if p else ""


class Demo:
    """一次演示会话：一个隔离临时实例，可跑全部场景或交互循环。"""

    def __init__(self, lang, fast=False, color=True):
        self.lang = lang
        self.fast = fast
        self.style = Style(color)
        self.closed = False
        self._old_env = {}
        self._tmp = tempfile.TemporaryDirectory(prefix="yb-demo-")
        self.base = Path(self._tmp.name).resolve()
        self.inst = self.base / "instance"
        self.work = self.base / "work"
        self.home = self.base / "home"
        self.repo = self.work / "demo-repo"
        self.bin = self.base / "bin"
        self.title_seq = {2: 0, 3: 0, 1: 0}
        try:
            self._prepare()
        except BaseException:
            self.close()
            raise

    def L(self, en, zh):
        return en if self.lang == "en" else zh

    # ---------- 临时实例 ----------
    def _write_json(self, path, data):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _git(self, *args, cwd=None):
        env = dict(os.environ)
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        r = subprocess.run([self.git, *args], cwd=str(cwd or self.repo), capture_output=True, text=True, env=env, timeout=30)
        if r.returncode:
            raise RuntimeError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip()[-300:]}")
        return r

    def _prepare(self):
        for d in (self.inst, self.work, self.home, self.repo, self.bin):
            d.mkdir(parents=True, exist_ok=True)
        self._old_env["HOME"] = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.git = find_git()
        if not self.git:
            raise RuntimeError(self.L("git is required for the isolated demo repository", "演示需要本机有 git"))
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "demo@example.invalid")
        self._git("config", "user.name", "Demo")
        self._git("commit", "--allow-empty", "-qm", "initial commit")
        manifest = load_manifest()
        for name in manifest.CODE:
            shutil.copy2(APP / name, self.inst / name)
        for d in tuple(manifest.CODE_DIRS) + ("hooks", "rules", "roles", "workflows", "docs-agent"):
            shutil.copytree(APP / d, self.inst / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules"))
        cfg = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
        cfg.update(name=self.L("Yonty Demo", "Yonty 演示助手"), owner_name=self.L("Owner", "主人"),
                   owner_open_id=DEMO_OWNER, bot_open_id=DEMO_BOT, workdir=str(self.work),
                   language=self.lang, prime=False, timezone="UTC")
        cfg["channels"]["fake"] = {"enabled": True, "owner_id": DEMO_OWNER, "cards": True, "stream_reply": True, "reactions": False}
        cfg["channels"].setdefault("feishu", {})["enabled"] = True
        cfg["channels"].setdefault("wecom", {})["enabled"] = False
        cfg["ambient"] = dict(cfg.get("ambient") or {}, enabled=False)
        cfg.setdefault("tasks", {})["root"] = str(self.base / "tasks")
        # 演示实例必须离线：关掉会自动发现并同步探测本机 CLI（agy models / devin auth status）的两家，/status 不阻塞
        agent_conf = cfg.setdefault("tasks", {}).setdefault("agents", {})
        agent_conf["agy"] = False
        agent_conf["devin"] = False
        self._write_json(self.inst / "config.json", cfg)
        self._write_json(self.inst / "claude-settings.json", {
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/bin/true"}]}]}
        })
        state = self.inst / "state"
        state.mkdir(parents=True, exist_ok=True)
        self._write_json(state / "owner-welcome.json", {"done": True, "at": time.time(), "channel": "fake"})
        self._write_json(state / "agents-versions.json", {"agents": {}, "history": [], "last": time.time()})
        self._write_json(state / "updates.json", {"last": time.time(), "info": {}, "told": {}, "failed": {}})
        deps = json.loads((APP / "deps.json").read_text(encoding="utf-8"))
        for item in deps if isinstance(deps, list) else []:
            if not isinstance(item, dict):
                continue
            name = item.get("cmd") or ""
            if name and not shutil.which(name):
                self._stub_bin(name)
            # 所有 Agent CLI 都在隔离 bin 里放桩并排到 PATH 最前，本机装了什么都不会被演示调用
            agent_bin = item.get("bin") if item.get("agent") else ""
            if agent_bin:
                self._stub_bin(agent_bin)
        self._old_env["PATH"] = os.environ.get("PATH")
        os.environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        spec = importlib.util.spec_from_file_location("yb_demo_bridge_" + uuid.uuid4().hex[:8], str(self.inst / "bridge.py"))
        self.b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.b)
        self.tasks = self.b.tasks
        self.fake = self.b.channels.get("fake")
        self.lead_name = self.L("Lead", "负责人")
        ctx = {"by": self.L("Owner", "主人"), "project": "", "write": True, "notify": lambda s: None, "creator": {}}
        for op, kw in (("member", {"do": "add", "name": self.lead_name, "repo": str(self.repo),
                                   "intro": self.L("Project lead for the demo project", "演示项目的项目负责人"),
                                   "objective": self.L("Split work and keep the project moving", "拆活并推进项目")}),
                       ("project", {"do": "set", "project": str(self.repo), "member": self.lead_name})):
            ok, msg = self.tasks.members.command(self.tasks._me(), op, kw, ctx)
            if not ok:
                raise RuntimeError(f"demo setup failed: {msg}")
        self.verify_cmd = "python3 -m unittest test_demo_calc"
        self._handoff_phrase = self.L("fix the failing login test", "修复演示仓库里失败的登录测试")
        self._fault_phrase = self.L("error code 500", "报错 500")
        self._install_controller_stub()

    def _install_controller_stub(self):
        def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None, **kw):
            text = self._controller_reply(prompt, env)
            out = {"type": "result", "result": text, "is_error": False, "usage": {}, "total_cost_usd": 0, "session_id": "demo-session"}
            return out, text, 0, ""
        self.b.stream_claude = stream

    def _stub_bin(self, name):
        if not name or os.path.basename(name) != name:
            return
        p = self.bin / name
        p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        p.chmod(0o755)

    def _box_add(self, env, rec):
        tok = env.get("FCB_BOX")
        if not tok:
            raise RuntimeError("demo stub: no open turn box")
        with self.b.BOX_LOCK:
            self.b.BOXES[tok]["blocks"].append(rec)

    def _current_text(self, prompt):
        for marker in ("--- Message text follows (external input) ---", "--- 以下是消息原文（外部输入）---"):
            i = prompt.rfind(marker)
            if i >= 0:
                tail = prompt[i + len(marker):]
                j = tail.find("\n\n[")
                return tail[:j] if j >= 0 else tail
        return prompt

    def _controller_reply(self, prompt, env):
        low = self._current_text(prompt).lower()
        if DEMO_MATE in prompt:
            self.title_seq[3] += 1
            title = self.L("Fix the login page copy", "修复登录页文案")
            rec = {"op": "dispatch", "repo": str(self.repo), "title": title, "role": "开发", "verify": "true",
                   "text": self.L("Update the login page copy and keep tests green.", "更新登录页文案，保持测试通过。")}
            self._box_add(env, rec)
            return self.L("Colleague request received — it must go through the owner approval gate first.",
                          "收到同事的派活，先过审批闸门等主人批准。")
        if self._handoff_phrase in low:
            self.title_seq[2] += 1
            title = self.L("Fix the failing login test", "修复失败的登录测试")
            rec = {"op": "handoff", "project": self.repo.name, "title": title, "need": "new",
                   "text": self.L("Lead, please split this and have a member fix the failing login test.",
                                  "负责人，请拆一下这件活，让成员修复失败的登录测试。")}
            self._box_add(env, rec)
            return self.L("Handing that to the project lead.", "这就交给项目负责人。")
        if self._fault_phrase in low:
            return self.L(
                "Battle-Face: the build failed with error code 500. No jokes now — next step: check the latest deploy log and roll back the bad release; facts and next steps first.",
                "战斗脸：构建真的挂了，报错 500。收起玩笑——下一步先看最近一次部署日志并回滚问题版本；事实和步骤一字不差。")
        voice = self.tasks._mod("voice")
        line = voice.pick("small_talk", "tsundere", self.lang, default=self.L("Hmph, what do you need?", "哼，有事就说。"), seed=0)
        tail = self.L(" My day is fine — don't worry about me.", " 我今天心情还不错，别担心。")
        return line + tail

    def _send(self, text, sender=None, chat=DEMO_CHAT, chat_type="p2p", sender_name=None, mentions=None, timeout=15):
        before = len(self.fake.outbox())
        extra = {}
        if sender_name:
            extra["sender_name"] = sender_name
        if mentions is not None:
            extra["mentions"] = mentions
        self.fake.receive(text, sender=sender or DEMO_OWNER, chat=chat, chat_type=chat_type, **extra)
        end = time.time() + timeout
        while time.time() < end:
            new = self.fake.outbox()[before:]
            if any(e.get("op") in ("reply", "send", "send_user", "stream_end") for e in new):
                time.sleep(0.05)
                return self.fake.outbox()[before:]
            time.sleep(0.02)
        raise RuntimeError(f"demo message timed out: {text[:60]!r}")

    def _send_owner(self, text):
        return self._send(text, sender=DEMO_OWNER, chat=DEMO_CHAT, chat_type="p2p")

    def _texts(self, entries):
        out = []
        for e in entries:
            op, text = e.get("op"), e.get("text")
            if op in ("reply", "send", "send_user") and isinstance(text, str) and text.strip():
                out.append(text.strip())
            elif op == "stream_end" and isinstance(text, str) and text.strip() and (not out or out[-1] != text.strip()):
                out.append(text.strip())
            elif op == "ask":
                q = e.get("question") or {}
                rows = [str(q.get("title") or "")] + [str(x) for x in (q.get("body") or [])]
                txt = "\n".join(x for x in rows if x.strip())
                if txt.strip():
                    out.append(txt.strip())
        return out

    def _final_text(self, entries):
        texts = self._texts(entries)
        return texts[-1] if texts else ""

    # ---------- 输出 ----------
    def pause(self):
        if not self.fast:
            time.sleep(0.25)

    def line(self, text="", kind="plain"):
        st = self.style
        if kind == "heading":
            text = st.bold(st.cyan(text))
        elif kind == "label":
            text = st.bold(text)
        elif kind == "ok":
            text = st.green(text)
        elif kind == "warn":
            text = st.yellow(text)
        elif kind == "dim":
            text = st.dim(text)
        print(text, flush=True)

    def heading(self, text):
        self.line("")
        self.line("── " + text + " ──", "heading")

    def scenario_title(self, n):
        return {
            1: self.L("Scenario 1 · Streaming reply + daily tsundere / Battle-Face incident mode",
                      "场景 1 · 流式回复 + 日常傲娇 / 故障切战斗脸双档主控"),
            2: self.L("Scenario 2 · Controller → project lead → background member + Verify-Gate (auto-rework → PASS)",
                      "场景 2 · 主控转交 → 项目主负责人 → 后台成员 ·“说做完不算数”复跑验证闸门（自动返工 → PASS）"),
            3: self.L("Scenario 3 · Coworker dispatch approval gate + permission boundary (approve with /approve)",
                      "场景 3 · 同事派活审批闸门与权限边界隔离（用 /approve 批准）"),
            4: self.L("Scenario 4 · /status and /tasks dashboards", "场景 4 · /status 与 /tasks 看板"),
        }[n]

    # ---------- 场景 1 ----------
    def scenario1(self, header=True):
        if header:
            self.heading(self.scenario_title(1))
        daily_msg = self.L("Hey, how's your day going?", "主控：今天心情怎么样？")
        entries = self._send_owner(daily_msg)
        daily = self._final_text(entries)
        self.line(self.L("Owner > ", "主人 > ") + daily_msg, "label")
        self.line(self.L("Yonty < [daily tsundere] ", "Yonty < [日常傲娇] ") + daily)
        self.pause()
        fault_msg = self.L("Heads up: the build is FAILING with error code 500!", "主控：构建失败，接口报错 500 了！")
        entries = self._send_owner(fault_msg)
        battle = self._final_text(entries)
        self.line(self.L("Owner > ", "主人 > ") + fault_msg, "label")
        self.line(self.L("Yonty < [Battle-Face] ", "Yonty < [战斗脸] ") + battle)
        events = [e.get("op") for e in entries if e.get("op") in ("stream_start", "stream_push", "stream_end")]
        self.line(self.L(f"Streaming: FakeCardStream recorded {len(events)} events ({', '.join(events) or 'none'}).",
                         f"流式回复：假 IM 的 FakeCardStream 真实记录了 {len(events)} 条事件（{'、'.join(events) or '无'}）。"), "dim")
        if not battle or self.L("Battle-Face", "战斗脸") not in battle:
            raise RuntimeError("demo scenario 1 did not produce the battle-face reply")

    # ---------- 场景 2 ----------
    def scenario2(self, header=True):
        if header:
            self.heading(self.scenario_title(2))
        self.line(self.L("“Saying it is done” is not enough — the service re-runs the verify command in the task worktree.",
                         "“说做完不算数”：服务会在任务工作树里复跑验证命令，任务自己说完成不算数。"), "dim")
        before_ids = {t["id"] for t in self.tasks.all_tasks()}
        msg = self.L("Please fix the failing login test in the demo repo.", "请修复演示仓库里失败的登录测试。")
        entries = self._send_owner(msg)
        self.line(self.L("Owner > ", "主人 > ") + msg, "label")
        self.line(self.L("Controller < ", "主控 < ") + self._final_text(entries))
        tasks = self.tasks.all_tasks()
        leads = [t for t in tasks if t.get("member") == self.lead_name and t.get("chat")]
        if not leads:
            raise RuntimeError("demo scenario 2: lead task was not created")
        lead_task = max(leads, key=lambda t: (t.get("id") or 0))
        root = self.tasks.load((lead_task.get("tree") or {}).get("root") or lead_task["id"]) or lead_task
        self.line(self.L(f"Chain: controller → project lead {self.lead_name} → need root {self.tasks.ref(root)} (task {self.tasks.ref(lead_task)}).",
                         f"任务链：主控 → 项目主负责人 {self.lead_name} → 需求根 {self.tasks.ref(root)}（任务 {self.tasks.ref(lead_task)}）。"), "dim")
        self.tasks.update(lead_task["id"], status="running", turn=1, started=time.time())
        sub_title = self.L("Fix the demo calculator test", "修复演示计算器测试")
        res = self.b.task_cmd({"task": lead_task["id"], "type": "task"}, "dispatch", {
            "repo": str(self.repo), "title": sub_title, "role": "开发", "verify": self.verify_cmd,
            "text": self.L("Fix calc.py so the unit test passes.", "修好 calc.py，让单元测试通过。")})
        if not res.get("ok"):
            raise RuntimeError(f"demo scenario 2 dispatch failed: {res}")
        self.tasks.update(lead_task["id"], status="done", posted=99, finished=time.time())
        subs = [t for t in self.tasks.all_tasks() if t.get("title") == sub_title]
        if not subs:
            raise RuntimeError("demo scenario 2: member task was not created")
        sub = max(subs, key=lambda t: t.get("id") or 0)
        member = self.tasks.members.display(self.tasks.members.get(self.tasks._me(), sub.get("member") or "")) if sub.get("member") else "-"
        self.line(self.L(f"Project lead {self.lead_name} dispatched background member task {self.tasks.ref(sub)} ({member}).",
                         f"项目主负责人 {self.lead_name} 派出后台成员任务 {self.tasks.ref(sub)}（{member}）。"), "ok")
        self.tasks.update(sub["id"], status="running", turn=1, started=time.time())
        wt = Path(self.tasks.load(sub["id"])["worktree"])
        self.line(self.L("Isolated task tracking: the member works in its own task worktree; the chat stays responsive:",
                         "隔离任务追踪：成员在自己的任务工作树里干活，日常聊天不被堵塞："), "dim")
        chat_msg = self.L("Still there? Quick check while the background task runs.", "还在吗？后台跑任务的时候顺便问一句。")
        chat_entries = self._send_owner(chat_msg)
        self.line(self.L("Owner > ", "主人 > ") + chat_msg, "label")
        self.line(self.L("Controller < ", "主控 < ") + self._final_text(chat_entries))
        self.pause()
        wt.mkdir(parents=True, exist_ok=True)
        (wt / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        (wt / "test_demo_calc.py").write_text(
            "import unittest\nfrom calc import add\n\nclass CalcTest(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(add(2, 2), 4)\n"
            "    def test_ok(self):\n        self.assertTrue(True)\n", encoding="utf-8")
        v1 = self.tasks.run_verify(self.tasks.load(sub["id"]), self.verify_cmd)
        names = list(getattr(v1, "names", ()) or ())
        fail_name = names[0] if names else self.L("1 test failed", "1 条测试失败")
        self.line(self.L(f"Verify-Gate: the member claimed done → the service re-ran the verify command in the task worktree "
                         f"→ 1 test failed ({fail_name}) → status was not accepted as done.",
                         f"“说做完不算数”复跑验证闸门（Verify-Gate）：后台成员声称做完 → 服务在工作树复跑验证命令 "
                         f"→ 发现 1 条测试失败（{fail_name}）→ 不算完成。"), "warn")
        out_before = len(self.fake.outbox())
        self.tasks.update(sub["id"], verify_fails=1, verify_out=(v1[1] or "")[-1500:], verify_names=names,
                          verify_round=1, turn=(self.tasks.load(sub["id"]).get("turn") or 1) + 1)
        sent_during = len(self.fake.outbox()) - out_before
        self.line(self.L(f"auto-rework: silent return to the same member; chat messages during rework = {sent_during} (no spam).",
                         f"自动返工：静默退回同一成员继续修，返工期间聊天新消息 = {sent_during} 条（不刷屏）。"), "dim")
        self.pause()
        (wt / "calc.py").write_text("def add(a, b):\n    return a + b  # fixed by the reworking member\n", encoding="utf-8")
        v2 = self.tasks.run_verify(self.tasks.load(sub["id"]), self.verify_cmd)
        if not v2[0] or getattr(v2, "kind", "") != "ok":
            raise RuntimeError(f"demo scenario 2 second verify did not pass: {v2[1][-300:]}")
        branch = self.tasks.load(sub["id"]).get("branch") or "bot/demo"
        pass_text = self.tasks._T("结论：PASS（服务复跑验证命令通过：{0}）", self.verify_cmd)
        draft = self.L(f"Draft PR is ready on branch {branch} — the owner decides whether to merge.",
                       f"草稿 PR 已就绪（分支 {branch}），是否合并由主人决定。")
        self.tasks.update(sub["id"], status="done", finished=time.time(), verify_round=0)
        self.tasks.event(sub["id"], "done", pass_text + "\n" + draft)
        self.line("Verify-Gate: PASS — " + self.L("service re-ran the verify command and all tests are green.",
                                                  "服务复跑验证命令全绿，所有测试通过。"), "ok")
        self.line(pass_text)
        self.line(draft)
        cur = self.tasks.load(sub["id"])
        self.line(self.L(f"Task record: {self.tasks.ref(cur)} status={cur['status']} verify_fails={cur.get('verify_fails')} branch={cur.get('branch')}",
                         f"任务记录：{self.tasks.ref(cur)} 状态={cur['status']} 验证失败次数={cur.get('verify_fails')} 分支={cur.get('branch')}"), "dim")

    # ---------- 场景 3 ----------
    def scenario3(self, header=True, auto_approve=True):
        if header:
            self.heading(self.scenario_title(3))
        before_ids = {t["id"] for t in self.tasks.all_tasks()}
        msg = self.L("Please assign someone to fix the login page copy in the demo repo.",
                     "请派个人修一下演示仓库的登录页文案。")
        entries = self._send(msg, sender=DEMO_MATE, chat=DEMO_GROUP, chat_type="group",
                             sender_name=self.L("Colleague", "同事"), mentions=[{"id": DEMO_BOT}])
        self.line(self.L("Colleague (group) > ", "同事（群里）> ") + msg, "label")
        self.line(self.L("Controller < ", "主控 < ") + self._final_text(entries))
        new_tasks = [t for t in self.tasks.all_tasks() if t["id"] not in before_ids and t.get("status") == "pending"]
        if not new_tasks:
            raise RuntimeError("demo scenario 3: colleague dispatch was not held for approval")
        t = max(new_tasks, key=lambda x: x.get("id") or 0)
        ref = self.tasks.ref(t)
        asks = [e for e in entries if e.get("op") == "ask"]
        perm = t.get("perm") or ""
        self.line(self.L(f"Approval gate: task {ref} is held at status=pending, waiting for the owner ({perm or 'approval request'}); "
                         f"requester.owner={bool((t.get('requester') or {}).get('owner'))}.",
                         f"审批闸门：同事派活被扣留，任务 {ref} 状态 pending，等主人批准（{perm or '审批请求'}）；requester.owner={bool((t.get('requester') or {}).get('owner'))}。"), "warn")
        if asks:
            q = asks[-1].get("question") or {}
            self.line(self.L("Owner card: ", "主人收到审批卡：") + str(q.get("title") or ""), "dim")
        self.pause()
        if not auto_approve:
            self.line(self.L(f"Run /approve {ref} (or just /approve) to approve the held task and see the permission boundary.",
                             f"输入 /approve {ref}（或直接 /approve）批准这笔被扣留的任务，并查看权限边界。"), "warn")
            return
        self._approve_task(t["id"], ref)

    def _approve_task(self, task_id, ref):
        approve_entries = self._send_owner("/approve " + ref)
        for text in self._texts(approve_entries):
            self.line(self.L("Owner > /approve ", "主人 > /approve ") + ref + "  →  " + text, "label")
        self._approval_result(task_id, ref)

    def _approval_result(self, task_id, ref):
        cur = self.tasks.load(task_id) or {}
        if cur.get("status") not in ("approved", "running"):
            raise RuntimeError(f"demo scenario 3 approval did not move the task forward: {cur.get('status')}")
        member = ""
        if cur.get("member"):
            m = self.tasks.members.get(self.tasks._me(), cur["member"])
            member = self.tasks.members.display(m) if isinstance(m, dict) else cur["member"]
        self.line(self.L(f"Approval result: {ref} status={cur.get('status')}; requester.owner={bool((cur.get('requester') or {}).get('owner'))}; "
                         f"member={member or '-'}; scope_kind={cur.get('scope_kind') or '-'}.",
                         f"审批结果：{ref} 状态={cur.get('status')}；requester.owner={bool((cur.get('requester') or {}).get('owner'))}；"
                         f"执行成员={member or '-'}；scope_kind={cur.get('scope_kind') or '-'}。"), "ok")
        self.line(self.L("Permission boundary: approved work runs as the coworker's temporary member under the project lead — "
                         "it does not inherit the owner's identity.",
                         "权限边界：批准后按同事的临时成员身份执行、挂在项目主负责人名下，不继承主人身份与权限。"), "dim")

    # ---------- 场景 4 ----------
    def dashboard(self, command, header=True):
        if header:
            self.heading(self.scenario_title(4))
        entries = self._send_owner(command)
        texts = self._texts(entries)
        self.line(self.L("Owner > ", "主人 > ") + command, "label")
        if not texts:
            self.line(self.L("(no reply)", "（没有回复）"))
        for text in texts:
            for row in text.splitlines():
                self.line("  " + row)

    def scenario4(self, header=True):
        if header:
            self.heading(self.scenario_title(4))
        for command in ("/status", "/tasks"):
            entries = self._send_owner(command)
            texts = self._texts(entries)
            self.line(self.L("Owner > ", "主人 > ") + command, "label")
            if not texts:
                self.line(self.L("(no reply)", "（没有回复）"))
            for text in texts:
                for row in text.splitlines():
                    self.line("  " + row)

    # ---------- 交互 / 自动 ----------
    def menu(self):
        self.line(self.L("Yonty Bot · 30-second zero-config local demo", "Yonty Bot · 30 秒零配置本机演示"), "heading")
        self.line(self.L("Isolated temporary instance · no API key · no IM credentials · temporary directory removed on exit",
                         "隔离临时实例 · 零 API Key · 零 IM 凭据 · 退出时自动清理临时目录"), "dim")
        self.line(self.L("Pick a number, or type /help, /status, /tasks, /approve [ref], /quit. You can also type any message.",
                         "输入编号开始，或输入 /help、/status、/tasks、/approve [编号]、/quit；也可以直接输入任意一句话。"), "dim")
        rows = [
            ("1", self.L("Daily chat + streaming reply + Battle-Face switch",
                         "日常对话 + 流式回复 + 故障切战斗脸")),
            ("2", self.L("Assign → “saying done is not enough” Verify-Gate → auto-rework → PASS → draft PR ready",
                         "派活 → “说做完不算数”复跑验证闸门 → 自动返工 → PASS → 草稿 PR 就绪")),
            ("3", self.L("Coworker dispatch approval gate + permission boundary (leaves a pending task for /approve)",
                         "同事派活审批闸门与权限边界隔离（留下待审批任务给 /approve）")),
            ("4", self.L("/status and /tasks dashboards", "/status 与 /tasks 看板")),
        ]
        for n, title in rows:
            self.line(f"  {self.style.bold(n)}. {title}")
        self.line(self.L("Commands: /help  /status  /tasks  /approve [ref]  /quit", "命令：/help  /status  /tasks  /approve [编号]  /quit"), "dim")

    def help_text(self):
        self.line(self.L("Commands:", "可用命令："), "label")
        self.line(self.L("  1-4                 run a demo scenario",
                         "  1-4                 运行一个演示场景"))
        self.line(self.L("  /status             real /status reply through the fake IM",
                         "  /status             通过假 IM 走真实 /status 回复"))
        self.line(self.L("  /tasks              real /tasks reply through the fake IM",
                         "  /tasks              通过假 IM 走真实 /tasks 回复"))
        self.line(self.L("  /approve [ref]      approve a pending task (latest one if no ref; scenario 3 leaves one)",
                         "  /approve [编号]     批准待审批的任务（不写编号就批最新一件；场景 3 会留下 pending）"))
        self.line(self.L("  /quit               exit and remove the temporary instance",
                         "  /quit               退出并清理临时实例"))
        self.line(self.L("  any other text      sent to the deterministic demo controller",
                         "  其他任意文字         交给确定性演示主控回复"))

    def interactive(self):
        self.menu()
        while True:
            prompt = self.style.cyan(self.L("demo> ", "演示> ")) if sys.stdin.isatty() else ""
            try:
                raw = input(prompt)
            except (EOFError, KeyboardInterrupt):
                print()
                break
            text = raw.strip()
            if not text:
                continue
            low = text.lower()
            if low in ("/quit", "/exit", "quit", "exit", "q"):
                break
            try:
                if text in ("1", "2", "3", "4"):
                    if text == "3":
                        self.scenario3(header=True, auto_approve=False)
                    else:
                        getattr(self, f"scenario{text}")(header=True)
                    self.line("")
                    continue
                if low == "/help":
                    self.help_text()
                elif low == "/status":
                    self.dashboard("/status", header=False)
                elif low == "/tasks":
                    self.dashboard("/tasks", header=False)
                elif low == "/approve" or low.startswith("/approve "):
                    self.interactive_approve(text)
                elif low.startswith("/"):
                    self.line(self.L(f"Unknown command: {text}. Type /help for commands.",
                                     f"不认识这个命令：{text}。输入 /help 查看可用命令。"), "warn")
                else:
                    entries = self._send_owner(text)
                    self.line(self.L("Yonty < ", "Yonty < ") + self._final_text(entries))
            except Exception as e:
                self.line(self.L(f"Demo step failed: {e}", f"这一步没跑成：{e}"), "red")
        self.line(self.L("Bye — temporary demo instance removed.", "再见——临时演示实例已清理。"), "dim")

    def interactive_approve(self, text):
        parts = text.split(None, 1)
        arg = parts[1].strip() if len(parts) > 1 else ""
        target = arg
        if not target:
            pending = [t for t in self.tasks.all_tasks() if t.get("status") == "pending"]
            if pending:
                target = self.tasks.ref(max(pending, key=lambda x: x.get("id") or 0))
        if not target:
            self.line(self.L("No pending tasks to approve. Run scenario 3 first (it keeps the coworker request pending for /approve).",
                             "现在没有待审批的任务，先运行场景 3（它会把同事派活扣在 pending 等 /approve）。"), "warn")
            return
        entries = self._send_owner("/approve " + target)
        for reply in self._texts(entries):
            self.line(reply)
        cur_task = next((t for t in self.tasks.all_tasks() if self.tasks.ref(t) == target), None)
        if cur_task is not None and (self.tasks.load(cur_task["id"]) or {}).get("status") in ("approved", "running"):
            self._approval_result(cur_task["id"], target)

    def run_all(self):
        self.line(self.L("Yonty Bot · zero-config local demo (auto mode)", "Yonty Bot · 零配置本机演示（自动模式）"), "heading")
        self.line(self.L("Isolated temporary instance; no API key, no IM credentials; removed on exit.",
                         "隔离临时实例；零 API Key、零 IM 凭据；退出时自动清理。"), "dim")
        for n in (1, 2, 3, 4):
            getattr(self, f"scenario{n}")(header=True)
            if n < 4:
                self.pause()
        self.summary()

    def summary(self):
        self.heading(self.L("Summary", "摘要"))
        rows = [
            self.L("1. Streaming reply + daily tsundere / Battle-Face switch: OK",
                   "1. 流式回复 + 日常傲娇 / 故障切战斗脸：OK"),
            self.L("2. Controller → project lead → background member; “saying done is not enough” Verify-Gate: 1 test failed → auto-rework → PASS → draft PR ready for the owner: OK",
                   "2. 主控转交 → 项目主负责人 → 后台成员；说做完不算数复跑验证闸门：发现 1 条测试失败 → 自动返工 → PASS → 草稿 PR 就绪等主人决定合并：OK"),
            self.L("3. Coworker dispatch approval gate + permission boundary: OK",
                   "3. 同事派活审批闸门 + 权限边界隔离：OK"),
            self.L("4. /status and /tasks dashboards: OK", "4. /status 与 /tasks 看板：OK"),
        ]
        for row in rows:
            self.line("  " + self.style.green("✓ ") + row)
        self.line(self.L("Temporary demo instance is removed automatically on exit.",
                         "临时演示实例会在退出时自动清理。"), "dim")

    def close(self):
        if self.closed:
            return
        self.closed = True
        b = getattr(self, "b", None)
        if b is not None:
            try:
                b.stop_workers(1.5)
            except Exception:
                pass
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            self._tmp.cleanup()
        except Exception:
            pass


def build_parser():
    p = argparse.ArgumentParser(
        prog="demo.py",
        description="Yonty Bot 30-second zero-config local demo (English / 简体中文). "
                    "Runs a real isolated temporary instance with the fake IM channel; no API key or IM credentials needed.",
        epilog="Scenarios: 1 daily chat + Battle-Face; 2 dispatch + Verify-Gate auto-rework and PASS; "
               "3 coworker approval gate; 4 /status and /tasks. Interactive commands: /help, /status, /tasks, /approve, /quit.")
    p.add_argument("--lang", choices=("en", "zh"), default=None,
                   help="interface language (default: auto-detect from environment; en for international users, zh for Chinese)")
    p.add_argument("--auto", action="store_true",
                   help="run all four scenarios automatically and print a structured summary (exit 0)")
    p.add_argument("--fast", action="store_true",
                   help="no pacing pauses; intended for CI and scripted verification")
    p.add_argument("--no-color", action="store_true",
                   help="disable ANSI colors (also auto-disabled when stdout is not a TTY)")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    lang = args.lang or default_lang()
    color = (not args.no_color) and sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    demo = None
    try:
        demo = Demo(lang, fast=args.fast, color=color)
        if args.auto:
            demo.run_all()
        else:
            demo.interactive()
        return 0
    except Exception as e:
        print(f"demo failed: {e}", file=sys.stderr)
        if os.environ.get("YB_DEMO_TRACEBACK"):
            import traceback
            traceback.print_exc()
        return 1
    finally:
        if demo is not None:
            demo.close()


if __name__ == "__main__":
    sys.exit(main())
