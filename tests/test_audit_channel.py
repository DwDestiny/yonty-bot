"""外发层唯一裁决器、精简 1–2 行服务回执与 /task 失败详情闭环（v6.11.0 Wave 2）。

Input:  test_direct.DirectBase 生成的临时实例（项目 proj 的主负责人 Max，假 Claude、假 lark）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的（短名一律 proj#83）；验证多屏审计压缩、MR 链接提取、服务注过滤、
        系统任务静默、显式直达去重、真人对话轮原样、失败/中断精简回执、群聊 @ 与继续提示、/task 失败详情。
"""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_direct_back as DB  # noqa: E402

SAMPLE_HANDBACK = "\n".join([
    "结论：没定验证命令，服务没复核",
    "",
    "它按失败交回，从 Pi 换 ZCode 接手。",
    "",
    "做了什么",
    "- 把登录页的文案和按钮对齐改好",
    "- 给 proj#83 补了回归测试",
    "- 更新了 docs/guide.md 里过时的说明",
    "- 顺手整理了 i18n 词表",
    "- 检查了移动端的两处样式",
    "- 把重复的常量收进一个文件",
    "- 给失败分支补了日志",
    "- 把旧的临时开关删掉",
    "- 统一了错误提示的写法",
    "- 确认没有动登录接口的入参",
    "",
    "怎么验证的",
    "- 跑了 python3 -m unittest tests.test_proj_page",
    "- 本地检查了 diff 没有多余文件",
    "- 复跑了失败用例两次都过",
    "- 确认测试没有联网",
    "- 看了构建产物的大小",
    "- 检查了没有新增依赖",
    "- 确认格式检查通过",
    "- 复核了接口兼容性",
    "- 检查了日志里没有敏感信息",
    "",
    "分支和合并请求",
    "- 分支 bot/proj-83-1225",
    "- 合并请求 https://github.com/example/proj/pull/83",
    "- 提交 1a2b3c4 已推送",
    "- 远端分支与本地一致",
    "- 没有合并主干",
    "- 没有发版",
    "",
    "还剩什么",
    "- 无",
    "- 后续可补一条端到端用例",
    "",
    "证据：logs/test.log",
    "证据：logs/diff.patch",
    "证据：logs/style.txt",
    "证据：logs/build.txt",
    "证据：logs/compat.txt",
    "",
    "任务最后的总结：",
    "把登录页的文案和按钮对齐改好，测试通过，已推送分支并建了合并请求。",
])


class Base(DB.Base):
    def delivery(self, who="Max", **kw):
        kw.setdefault("thing", f"成员-{who}")
        return self.e.task(member=who, title=kw.pop("title", "交付任务"), status=kw.pop("status", "running"), **kw)

    def finish_event(self, t, kind, text, **ev):
        status = {"done": "done", "failed": "failed", "question": "waiting"}[kind]
        self.t.update(t["id"], status=status, **({"finished": time.time()} if kind == "done" else {}))
        self.t.event(t["id"], kind, text, **dict({"body": text, "note": ""}, **ev))
        self.e.tick(); self.b.delivery_tick(); self.e.drain()

    def relay(self, t, kind, text, result=None, **ev):
        self.t.event(t["id"], kind, text, **dict({"body": text, "note": ""}, **ev))
        idx = len(self.t.events(t["id"])) - 1
        event = self.t.events(t["id"])[idx]
        orig = self.b.run_claude
        self.b.run_claude = lambda *a, **k: result
        try:
            self.b.task_relay({"relay": True, "task": t["id"], "idx": idx, "event": event})
        finally:
            self.b.run_claude = orig

    def sent_texts(self, needle):
        return [str(c) for a, mid, c in self.e.sent if needle in str(c)]


class AuditSummaryAndBriefReceiptTest(Base):
    def test_multiscreen_handback_condenses_to_two_line_receipt_zh_and_en(self):
        """40 行多屏审计样本压成中英双语 2–3 行精简回执：含 /task proj#83 与摘要，绝不倒出内部审计原文和成员署名。"""
        self.assertGreaterEqual(len(SAMPLE_HANDBACK.splitlines()), 40)
        t = self.e.task(member="Max", thing="成员-Max", title="多屏审计", status="done")
        self.t.update(t["id"], _touch=False, project="proj", num=83)
        t = self.t.load(t["id"])
        self.assertEqual(self.t.ref(t), "proj#83")
        ev = {"kind": "done", "text": SAMPLE_HANDBACK, "body": SAMPLE_HANDBACK}
        zh = self.b.brief_receipt(t, ev, member_display="Max")
        old = self.t.LANG
        try:
            self.t.LANG = "en"
            en = self.b.brief_receipt(t, ev, member_display="Max")
        finally:
            self.t.LANG = old
        for lang, out in (("zh", zh), ("en", en)):
            with self.subTest(lang=lang):
                self.assertLessEqual(len(out.splitlines()), 3, out)
                self.assertIn("/task proj#83", out)
                self.assertIn("把登录页的文案和按钮对齐改好", out)
                self.assertIn("https://github.com/example/proj/pull/83", out)
                for bad in ("没定验证命令", "从 Pi 换 ZCode", "做了什么", "证据：", "【"):
                    self.assertNotIn(bad, out)
        self.assertIn("任务回报 · 合并请求：", zh)
        self.assertIn("Task report · MR:", en)
        self.assertIn("Max · proj#83 完成：", zh)
        self.assertIn("Max · proj#83 completed:", en)
        self.assertEqual(self.b.audit_summary("结论：做完了 SILENT-1", kind="done"), "做完了 SILENT-1")
        self.assertEqual(self.b.audit_summary("结论：没定验证命令，服务没复核", kind="done"), "没定验证命令，服务没复核")
        self.assertEqual(self.b.audit_summary("## 完成报告\n已修复登录页按钮对齐", kind="done"), "已修复登录页按钮对齐")
        self.assertEqual(self.b.audit_summary("## 完成报告", kind="done"), "完成报告")
        self.assertEqual(self.b.audit_summary("", kind="done"), self.t.tr("receipt.no_detail"))

    def test_mr_url_extracted_for_github_gitlab_codeup_without_cjk_punctuation(self):
        """GitHub/GitLab/Codeup 的合并请求链接都认，尾随中英文标点剥干净，找不到返回空串。"""
        g = self.b.brief_receipt.__globals__
        self.assertNotIn("_extract_mr_url", g["__all__"])
        extract = g["_extract_mr_url"]
        cases = [
            ("见 https://github.com/example/proj/pull/83。后面", "https://github.com/example/proj/pull/83"),
            ("（https://github.com/example/proj/pulls/12）", "https://github.com/example/proj/pulls/12"),
            ("https://gitlab.example.test/team/proj/-/merge_requests/42）；", "https://gitlab.example.test/team/proj/-/merge_requests/42"),
            ("https://codeup.example.test/team/proj/change_requests/7，", "https://codeup.example.test/team/proj/change_requests/7"),
            ("https://codeup.example.test/team/proj/changeRequests/8.", "https://codeup.example.test/team/proj/changeRequests/8"),
            ("https://codeup.example.test/team/proj/changes/9!?", "https://codeup.example.test/team/proj/changes/9"),
            ("没有链接", ""),
        ]
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual(extract(text), want)
        self.assertEqual(extract(""), "")
        self.assertEqual(extract(None), "")

    def test_actionable_note_keeps_clean_and_hooks_while_dropping_internal_notes(self):
        """服务注保留要人动手的告警（/task clean、clone 钩子、服务代交提交号）、权限/隐私拦截与失败交接链，只清理首尾空白和重复空行；done 正文里的 handover_note 仍由 audit_summary 彻底剔除。"""
        g = self.b.brief_receipt.__globals__
        self.assertNotIn("_actionable_note", g["__all__"])
        act = g["_actionable_note"]
        hf_zh = self.t.i18n.tr("zh", "tasks.handover_fail_event", why="原因", old="Antigravity", new="Devin")
        hf_en = self.t.i18n.tr("en", "tasks.handover_fail_event", why="原因", old="Antigravity", new="Devin")
        note = "\n\n".join([
            "交回时工作树里还有没提交的改动，服务代交没成：git 提交没成。改动还在工作树 /tmp/example 里，没进任务分支；不要直接清理。要取出，处理好原因后请主人发 /task clean proj#83 存档后清，服务会先存成存档提交再删工作树。",
            hf_zh,
            "（有路径被隐私规则拦下（不是权限范围），工具：Bash）",
            "（有些操作被权限拦下了：Read、Bash）",
            hf_en,
            "(some operations were blocked by permissions: Bash)",
            "成员没提交的改动服务已代为提交（提交 abc1234）。",
            "这次任务是在独立 clone 里提交的，主仓库本地配置的提交钩子（pre-commit）没有在 clone 里执行；合并前请在主仓库复核或手工跑一遍这些检查。",
        ])
        out = act(note)
        for keep in ("/task clean proj#83", "提交 abc1234", "提交钩子（pre-commit）",
                     "（有路径被隐私规则拦下（不是权限范围），工具：Bash）",
                     "（有些操作被权限拦下了：Read、Bash）",
                     "(some operations were blocked by permissions: Bash)",
                     "这次先试了 Antigravity", "服务已自动换 Devin 接手", hf_zh, hf_en):
            self.assertIn(keep, out)
        self.assertEqual(act("\n\n" + note.replace("\n\n", "\n\n\n\n") + "  \n"), out, "只清理首尾空白和重复空行")
        for lang in ("zh", "en"):
            hf = self.t.i18n.tr(lang, "tasks.handover_fail_event", why="原因", old="Antigravity", new="Devin")
            dp = self.t.i18n.tr(lang, "tasks.denied_private", tools="Bash")
            self.assertEqual(act(hf), hf, hf)
            self.assertEqual(act(dp), dp)
        self.assertEqual(act(""), "")
        self.assertEqual(act(None), "")
        t = self.delivery(title="失败带注")
        self.finish_event(t, "failed", "结论：BLOCKED（测试挂了 NOTE-1）", note=note)
        rec = next(r for r in self.t.dl.load(self.me) if r.get("direct") and "NOTE-1" in r["text"])
        kept = rec.get("note") or ""
        self.assertIn("/task clean proj#83", kept)
        self.assertIn("隐私规则", kept)
        self.assertIn("权限拦下", kept)
        self.assertIn("这次先试了 Antigravity", kept)
        self.assertIn("服务已自动换 Devin 接手", kept)
        self.assertNotIn("服务注：", kept, "note 字段不自封，消费方统一包一层")
        card = [x for x in self.dms() if "NOTE-1" in x]
        self.assertEqual(len(card), 1, self.dms())
        self.assertEqual(card[0].count("服务注"), 1, "服务注只包一层")
        # done 正文里的 handover_note 仍由 audit_summary 彻底剔除（中英都查）
        for lang, why in (("zh", "原因"), ("en", "reason")):
            he = self.t.i18n.tr(lang, "tasks.handover_event", why=why, old="Antigravity", new="Devin")
            body = "结论：没定验证命令，服务没复核\n\n" + he + "\n\n任务最后的总结：\n把登录页改好 DONE-NOTE-" + lang
            summary = self.b.audit_summary(body, kind="done")
            self.assertIn("把登录页改好 DONE-NOTE-" + lang, summary)
            for bad in ("Antigravity", "Devin", why):
                self.assertNotIn(bad, summary)


class HumanEventChannelDecouplingTest(Base):
    def test_system_webhook_and_schedule_done_are_silent_but_explicit_send_and_failed_deliver(self):
        """webhook 发起任务 done 静默（记决策与抄送、/task 可查全文）；定时交付 done 发 1–2 行精简回执；人类任务 webhook 唤醒轮 done 发精简回执；webhook/定时 failed 发精简失败回执；显式 send 照送不重复；失败/中断发精简回执；下级→上级收件箱仍完整送达。"""
        silent_kind = self.t.plabel("decision", "system_task_silent")
        t = self.delivery(title="定时完成", schedule="proj#S1")
        self.t.update(t["id"], requester={"channel": "feishu", "id": "schedule", "name": "定时任务", "owner": False})
        t = self.t.load(t["id"]); ref = self.t.ref(t)
        self.e.sent.clear()
        self.finish_event(t, "done", "结论：做完了 SCHED-DONE-1\n\n多屏细节不该发出去 SCHED-DETAIL-1")
        got = self.sent_texts("SCHED-DONE-1")
        self.assertEqual(len(got), 1, self.e.sent)
        self.assertLessEqual(len(got[0].splitlines()), 3, got[0])
        self.assertIn("/task " + ref, got[0])
        self.assertNotIn("SCHED-DETAIL-1", got[0])
        self.assertFalse([d for d in self.e.decisions() if d.get("kind") == silent_kind and d.get("task") == ref])
        detail = self.b.task_command(self.e.ev(f"/task info {ref}"))
        self.assertIn("SCHED-DONE-1", detail)

        w = self.delivery(title="事件完成", initiator=self.t.system_initiator("webhook", ref="hook-1"))
        refw = self.t.ref(w)
        self.e.sent.clear()
        self.finish_event(w, "done", "结论：做完了 HOOK-DONE-1\n\n多屏细节不该发出去 HOOK-DETAIL-1")
        self.assertFalse(self.sent_texts("HOOK-DONE-1"), self.e.sent)
        self.assertEqual([x for x in self.dms() if "HOOK-DONE-1" in x], [])
        rows = [d for d in self.e.decisions() if d.get("kind") == silent_kind and d.get("task") == refw]
        self.assertTrue(rows, self.e.decisions())
        self.assertEqual((rows[-1].get("why"), rows[-1].get("member")), ("done", "Max"))
        cc = [r for r in self.b.cc_rows() if r["who"] == "Max" and r["dir"] == "→" + silent_kind and self.t.tr("receipt.cc_silent", ref=refw) in r["text"]]
        self.assertTrue(cc, self.b.cc_rows())

        for label, kw, ref_key, raw in (
            ("定时失败", {"schedule": "proj#S2"}, "SCHED-FAIL", "结论：BLOCKED（定时卡住 SCHED-FAIL-1）\n\n多屏细节 SCHED-FAIL-DETAIL-1"),
            ("事件失败", {"initiator": self.t.system_initiator("webhook", ref="hook-f")}, "HOOK-FAIL", "结论：BLOCKED（事件卡住 HOOK-FAIL-1）\n\n多屏细节 HOOK-FAIL-DETAIL-1"),
        ):
            with self.subTest(label=label):
                x = self.delivery(title=label, **kw)
                if kw.get("schedule"):
                    self.t.update(x["id"], requester={"channel": "feishu", "id": "schedule", "name": "定时任务", "owner": False})
                    x = self.t.load(x["id"])
                rx = self.t.ref(x)
                self.e.sent.clear()
                self.finish_event(x, "failed", raw)
                msgs = self.sent_texts(rx)
                self.assertEqual(len(msgs), 1, self.e.sent)
                self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
                self.assertIn("失败", msgs[0]); self.assertIn(ref_key + "-1", msgs[0])
                self.assertIn("/task " + rx, msgs[0]); self.assertNotIn(ref_key + "-DETAIL-1", msgs[0])
                self.assertFalse([d for d in self.e.decisions() if d.get("kind") == silent_kind and d.get("task") == rx])

        # 人类来源任务被 watch_fire 唤醒（带 ext_owner_turn + wh: 事件，无真人指令）：
        # 不是系统发起的任务，完成仍发 1–2 行精简服务回执（不静默、不喷多屏审计全文）
        wh = self.t._mod("webhook")
        h = self.delivery(title="事件唤醒人类任务", status="done")
        refh = self.t.ref(h)
        turn = (h.get("turn") or 0) + 1
        ww = wh.add(self.t.ROOT, "proj", "gh", h["id"], "", "看看", "主人")
        self.b.watch_fire(ww, "gh", {"delivery": "d-wake-human-brief"}, b'{"text": "hi @me"}')
        hw = self.t.load(h["id"])
        self.assertEqual((hw["status"], hw.get("ext_owner_turn")), ("approved", turn), hw)
        self.assertTrue(self.t.is_system_task(hw))
        self.assertFalse(self.t.is_system_origin(hw))
        self.t.update(h["id"], status="running", turn=turn)
        hw = self.t.load(h["id"])
        wake_raw = "结论：做完了 WAKE-BRIEF-1\n\n多屏细节不该发出去 WAKE-DETAIL-1"
        action, brief_text, reason = self.b.human_event_action(hw, {"kind": "done", "text": wake_raw, "body": wake_raw})
        self.assertEqual((action, reason), ("brief", ""))
        self.assertLessEqual(len(brief_text.splitlines()), 3, brief_text)
        self.assertIn("WAKE-BRIEF-1", brief_text); self.assertIn("/task " + refh, brief_text)
        self.assertNotIn("WAKE-DETAIL-1", brief_text)
        self.e.sent.clear()
        self.finish_event(self.t.load(h["id"]), "done", wake_raw)
        got = [x for x in self.dms() if "WAKE-BRIEF-1" in x]
        self.assertEqual(len(got), 1, self.dms())
        self.assertLessEqual(len(got[0].splitlines()), 3, got[0])
        self.assertIn("/task " + refh, got[0])
        self.assertNotIn("WAKE-DETAIL-1", got[0])
        self.assertFalse([d for d in self.e.decisions() if d.get("kind") == silent_kind and d.get("task") == refh])

        h2 = self.delivery(title="事件唤醒后人类介入", status="done")
        refh2 = self.t.ref(h2)
        turn2 = (h2.get("turn") or 0) + 1
        ww2 = wh.add(self.t.ROOT, "proj", "gh", h2["id"], "", "看看", "主人")
        self.b.watch_fire(ww2, "gh", {"delivery": "d-wake-human-brief"}, b'{"text": "hi @me"}')
        self.t.inbox_add(h2["id"], "主人", True, "本轮真人插话", kind="指令")
        h2w = self.t.load(h2["id"])
        self.assertFalse(self.t.is_system_task(h2w))
        self.t.update(h2["id"], status="running", turn=turn2)
        h2w = self.t.load(h2["id"])
        action, brief_text, _ = self.b.human_event_action(h2w, {"kind": "done", "text": "结论：做完了 WAKE-BRIEF-2", "body": "结论：做完了 WAKE-BRIEF-2"})
        self.assertEqual(action, "brief")
        self.assertIn("WAKE-BRIEF-2", brief_text)
        self.e.sent.clear()
        self.finish_event(self.t.load(h2["id"]), "done", "结论：做完了 WAKE-BRIEF-2")
        brief = [x for x in self.dms() if "WAKE-BRIEF-2" in x]
        self.assertEqual(len(brief), 1, self.dms())
        self.assertLessEqual(len(brief[0].splitlines()), 3, brief[0])
        self.assertIn("/task " + refh2, brief[0])
        self.assertFalse([d for d in self.e.decisions() if d.get("kind") == silent_kind and d.get("task") == refh2])

        e = self.delivery(title="显式完成")
        self.assertTrue(self.cmd(e, "send", "--to", "主人", "--kind", "完成", "--text", "显式交付 SEND-OK-1")["ok"])
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if "SEND-OK-1" in x]), 1, self.dms())
        self.finish_event(e, "done", "显式交付 SEND-OK-1")
        self.assertEqual(len([x for x in self.dms() if "SEND-OK-1" in x]), 1, self.dms())
        self.assertTrue([d for d in self.e.decisions() if d.get("kind") == self.t.plabel("decision", "explicit_direct_skip") and d.get("task") == self.t.ref(e)])

        f = self.delivery(title="失败回执")
        reff = self.t.ref(f)
        raw = "结论：BLOCKED（任务交回：卡住了）\n\n它按失败交回，从 Pi 换 ZCode 接手。\n\n做了什么\n- 把登录页改到一半\n\n证据：logs/a.log"
        self.e.sent.clear()
        self.finish_event(f, "failed", raw)
        fail_msgs = [x for x in self.dms() if reff in x]
        self.assertEqual(len(fail_msgs), 1, self.dms())
        self.assertLessEqual(len(fail_msgs[0].splitlines()), 3, fail_msgs[0])
        self.assertIn("失败", fail_msgs[0]); self.assertIn("/task " + reff, fail_msgs[0])
        for bad in ("它按失败交回", "证据：", "做了什么"):
            self.assertNotIn(bad, fail_msgs[0])

        l = self.e.task(title="中断回执", status="lost")
        refl = self.t.ref(l)
        self.e.sent.clear()
        self.relay(l, "lost", "后台进程没了 LOST-RECEIPT-1", result=None)
        lost_msgs = self.sent_texts(refl)
        self.assertEqual(len(lost_msgs), 1, self.e.sent)
        self.assertLessEqual(len(lost_msgs[0].splitlines()), 3, lost_msgs[0])
        self.assertIn("LOST-RECEIPT-1", lost_msgs[0]); self.assertIn("/task " + refl, lost_msgs[0])

        self.member("Bob", parent="Max")
        mt = self.e.task(member="Max", thing="成员-Max", title="主对话", status="running")
        self.t.update(mt["id"], chat=True)
        mt = self.t.load(mt["id"])
        bt = self.delivery(who="Bob", title="下级交付")
        self.e.sent.clear()
        full = "结论：没定验证命令，服务没复核\n\n它按失败交回，从 Pi 换 ZCode 接手。\n\n做了什么\n- 把下级页面改好了 SUB-FULL-1\n\n证据：logs/b.log"
        self.finish_event(bt, "done", full)
        got = [x for x in self.t.inbox_items(mt["id"]) if "SUB-FULL-1" in x["text"]]
        self.assertEqual(len(got), 1, self.t.inbox_items(mt["id"]))
        self.assertIn("证据：logs/b.log", got[0]["text"]); self.assertIn("做了什么", got[0]["text"])
        self.assertFalse(self.sent_texts("SUB-FULL-1"), self.e.sent)

    def test_human_delivery_explicit_send_suppresses_done_but_midturn_note_and_failed_do_not(self):
        """真人交付：显式 send 完成抑制收尾重复；中途留言/问题不吞收尾精简回执；未显式 send 发 1–2 行回执；失败/中断永不抑制。"""
        t = self.delivery(title="显式完成交付")
        self.assertTrue(self.cmd(t, "send", "--to", "主人", "--kind", "完成", "--text", "显式完成 EXPLICIT-OK-1")["ok"])
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if "EXPLICIT-OK-1" in x]), 1, self.dms())
        self.finish_event(t, "done", "显式完成 EXPLICIT-OK-1")
        self.assertEqual(len([x for x in self.dms() if "EXPLICIT-OK-1" in x]), 1, self.dms())
        self.assertEqual(len([r for r in self.t.dl.load(self.me) if r.get("direct") and "EXPLICIT-OK-1" in r["text"]]), 1)
        self.assertTrue([d for d in self.e.decisions() if d.get("kind") == self.t.plabel("decision", "explicit_direct_skip") and d.get("task") == self.t.ref(t)])

        m = self.delivery(title="中途留言")
        self.assertTrue(self.cmd(m, "send", "--to", "主人", "--kind", "留言", "--text", "中途留言 MID-NOTE-1")["ok"])
        self.assertTrue(self.cmd(m, "send", "--to", "主人", "--kind", "问题", "--text", "中途问题 ASK-MID-1")["ok"])
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if "MID-NOTE-1" in x]), 1, self.dms())
        self.assertEqual(len([x for x in self.dms() if "ASK-MID-1" in x]), 1, self.dms())
        self.e.sent.clear()
        self.finish_event(m, "done", "收尾总结 FINAL-MID-1")
        final = [x for x in self.dms() if "FINAL-MID-1" in x]
        self.assertEqual(len(final), 1, self.dms())
        self.assertLessEqual(len(final[0].splitlines()), 3, final[0])
        self.assertIn("/task " + self.t.ref(m), final[0])
        self.assertNotIn("【Max", final[0])
        rec = next(r for r in self.t.dl.load(self.me) if r.get("direct") and "FINAL-MID-1" in r["text"])
        self.assertTrue(rec.get("svc"))

        f = self.delivery(title="失败不被吞")
        self.assertTrue(self.cmd(f, "send", "--to", "主人", "--kind", "完成", "--text", "先报完成 SENT-DONE-3")["ok"])
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if "SENT-DONE-3" in x]), 1, self.dms())
        self.e.sent.clear()
        self.finish_event(f, "failed", "结论：BLOCKED（测试挂了 FAIL-NEVER-3）")
        fail = [x for x in self.dms() if "FAIL-NEVER-3" in x]
        self.assertEqual(len(fail), 1, self.dms())
        self.assertLessEqual(len(fail[0].splitlines()), 3, fail[0])
        self.assertIn("/task " + self.t.ref(f), fail[0]); self.assertNotIn("【Max", fail[0])
        frec = next(r for r in self.t.dl.load(self.me) if r.get("direct") and "FAIL-NEVER-3" in r["text"])
        self.assertTrue(frec.get("svc"))
        action, text, reason = self.b.human_event_action(f, {"kind": "lost", "text": "中断了 LOST-NEVER-3"}, member_display="Max", recs=self.t.dl.load(self.me))
        self.assertEqual(action, "brief"); self.assertIn("LOST-NEVER-3", text); self.assertIn("/task " + self.t.ref(f), text)

    def test_human_chat_round_stays_verbatim_and_failed_chat_shows_task_detail(self):
        """真人 chat=True 完成保持原样直达；chat=True 在 failed/lost 时 /task 展示 delivery_detail_lines。"""
        t = self.running()
        self.e.sent.clear()
        self.finish_event(t, "done", "对话答复 CHAT-VERBATIM-1", note="服务注 CHAT-NOTE-1")
        dm = [x for x in self.dms() if "CHAT-VERBATIM-1" in x]
        self.assertEqual(len(dm), 1, self.dms())
        self.assertTrue(dm[0].startswith("【Max · 宣发经理】\n对话答复 CHAT-VERBATIM-1"), dm[0])
        self.assertIn("服务注：服务注 CHAT-NOTE-1", dm[0])
        rec = next(r for r in self.t.dl.load(self.me) if r.get("direct") and "CHAT-VERBATIM-1" in r["text"])
        self.assertFalse(rec.get("svc"))

        x = self.e.task(member="Max", thing="成员-Max", title="对话失败", status="running")
        self.t.update(x["id"], chat=True)
        body = "结论：BLOCKED（对话卡住 CHAT-FAIL-1）\n\n任务最后的回复：\n完整对话正文 CHAT-BODY-1"
        self.t.update(x["id"], status="failed")
        self.t.event(x["id"], "failed", body, body=body, note="")
        detail = self.b.task_command(self.e.ev(f"/task info {self.t.ref(x)}"))
        self.assertIn(self.t.tr("task.delivery.head"), detail)
        self.assertIn("CHAT-FAIL-1", detail); self.assertIn("CHAT-BODY-1", detail)
        self.assertIn(self.t.tr("task.unmet.head"), detail)

        y = self.e.task(member="Max", thing="成员-Max", title="对话中断", status="running")
        self.t.update(y["id"], chat=True)
        self.t.update(y["id"], status="lost")
        self.t.event(y["id"], "lost", "后台进程没了 CHAT-LOST-1", body="后台进程没了 CHAT-LOST-1", note="")
        detail2 = self.b.task_command(self.e.ev(f"/task info {self.t.ref(y)}"))
        self.assertIn("CHAT-LOST-1", detail2)

        z = self.e.task(member="Max", thing="成员-Max", title="对话完成", status="done")
        self.t.update(z["id"], chat=True)
        zbody = "结论：做完了 CHAT-DONE-1\n\n任务最后的回复：\n完整对话正文 CHAT-DONE-BODY-1"
        self.t.event(z["id"], "done", zbody, body=zbody, note="")
        detail3 = self.b.task_command(self.e.ev(f"/task info {self.t.ref(z)}"))
        self.assertIn(self.t.tr("task.delivery.head"), detail3)
        self.assertIn("CHAT-DONE-1", detail3); self.assertIn("CHAT-DONE-BODY-1", detail3)
        self.assertIn(self.t.tr("task.unmet.head"), detail3)

        w = self.e.task(member="Max", thing="成员-Max", title="对话长回报", status="running")
        self.t.update(w["id"], chat=True)
        long_body = "结论：BLOCKED（对话长回报 CHAT-LONG-1）\n" + "正文" * 1300 + "\nTAIL-2500-MARKER"
        self.assertGreater(len(long_body), 2500)
        self.t.update(w["id"], status="failed")
        self.t.event(w["id"], "failed", long_body, body=long_body, note="")
        short = self.b.task_detail(self.t.load(w["id"]), True, full=False)
        full = self.b.task_detail(self.t.load(w["id"]), True, full=True)
        self.assertIn("CHAT-LONG-1", short)
        self.assertNotIn("TAIL-2500-MARKER", short)
        self.assertIn("TAIL-2500-MARKER", full)
        self.assertIn("TAIL-2500-MARKER", self.b.task_command(self.e.ev(f"/task info {self.t.ref(w)}")))

    def test_task_relay_fallback_and_relay_off_use_human_event_action(self):
        """task_relay 主控失败/静默兜底与 bridge_watch RELAY_ON=False 都按 human_event_action：webhook 发起任务 done 静默、定时 done 精简回执、交付 done/failed 精简回执、群聊带 @ 与群继续提示；主控显式 reply 照常送出。"""
        s = self.e.task(title="系统兜底", status="running", initiator=self.t.system_initiator("webhook", ref="hook-9"))
        ref = self.t.ref(s)
        self.e.sent.clear()
        self.relay(s, "done", "结论：做完了 RELAY-SYS-1", result=None)
        self.assertFalse(self.sent_texts("RELAY-SYS-1"), self.e.sent)
        self.assertTrue([d for d in self.e.decisions() if d.get("kind") == self.t.plabel("decision", "system_task_silent") and d.get("task") == ref and d.get("why") == "done"])
        self.assertEqual(self.t.load(s["id"])["posted"], 1)

        sc = self.e.task(title="定时兜底", status="running", schedule="proj#S9")
        refsc = self.t.ref(sc)
        self.e.sent.clear()
        self.relay(sc, "done", "结论：做完了 RELAY-SCHED-1\n\n多屏细节 RELAY-SCHED-DETAIL-1", result=None)
        msgs = self.sent_texts(refsc)
        self.assertEqual(len(msgs), 1, self.e.sent)
        self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
        self.assertIn("RELAY-SCHED-1", msgs[0]); self.assertIn("/task " + refsc, msgs[0])
        self.assertNotIn("RELAY-SCHED-DETAIL-1", msgs[0])
        self.assertFalse([d for d in self.e.decisions() if d.get("kind") == self.t.plabel("decision", "system_task_silent") and d.get("task") == refsc])

        d = self.e.task(title="交付兜底完成", status="running")
        refd = self.t.ref(d)
        self.e.sent.clear()
        raw = "结论：没定验证命令，服务没复核\n\n它按失败交回，从 Pi 换 ZCode 接手。\n\n做了什么\n- 把接口补好了 RELAY-DONE-1\n\n证据：logs/d.log"
        self.relay(d, "done", raw, result=self.b.AMB_SILENT)
        msgs = self.sent_texts(refd)
        self.assertEqual(len(msgs), 1, self.e.sent)
        self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
        self.assertIn("RELAY-DONE-1", msgs[0]); self.assertIn("/task " + refd, msgs[0])
        self.assertNotIn("没定验证命令", msgs[0]); self.assertNotIn("做了什么", msgs[0])

        f = self.e.task(title="交付兜底失败", status="running")
        reff = self.t.ref(f)
        self.e.sent.clear()
        self.relay(f, "failed", "结论：BLOCKED（任务交回：卡住了）\n\n它按失败交回，从 Pi 换 ZCode 接手。\n\n做了什么\n- 做到一半 RELAY-FAIL-1\n\n证据：logs/f.log", result=None)
        msgs = self.sent_texts(reff)
        self.assertEqual(len(msgs), 1, self.e.sent)
        self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
        self.assertIn("RELAY-FAIL-1", msgs[0]); self.assertIn("/task " + reff, msgs[0]); self.assertIn("失败", msgs[0])

        g = self.e.task(title="群里失败", status="running", origin={"channel": "feishu", "chat_id": "oc_g", "chat_type": "group", "message_id": "om_grp", "key": "grp:oc_g"})
        refg = self.t.ref(g)
        self.t.inbox_add(g["id"], "主人", True, "群里还有一条没办", kind="指令")
        self.e.sent.clear()
        self.relay(g, "failed", "结论：BLOCKED（测试挂了 GROUP-FAIL-1）", result=None)
        msgs = self.sent_texts(refg)
        self.assertEqual(len(msgs), 1, self.e.sent)
        self.assertIn("<at ", msgs[0]); self.assertIn("在群里回复", msgs[0]); self.assertIn("GROUP-FAIL-1", msgs[0])
        self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])

        r = self.e.task(title="主控显式回复", status="running")
        refr = self.t.ref(r)
        self.e.sent.clear()
        self.relay(r, "done", "结论：做完了 RAW-IGNORED-1", result="主控显式回复 REPLY-OK-1")
        msgs = self.sent_texts(refr)
        self.assertEqual(len(msgs), 1, self.e.sent)
        self.assertIn("REPLY-OK-1", msgs[0]); self.assertNotIn("RAW-IGNORED-1", msgs[0])

        orig_on = self.b.RELAY_ON
        self.b.RELAY_ON = False
        try:
            ws = self.delivery(title="看门狗系统完成", initiator=self.t.system_initiator("webhook", ref="hook-watch"))
            refws = self.t.ref(ws)
            self.t.event(ws["id"], "done", "结论：做完了 WATCH-SYS-1")
            self.e.sent.clear(); self.e.tick()
            self.assertFalse(self.sent_texts("WATCH-SYS-1"), self.e.sent)
            self.assertTrue([d for d in self.e.decisions() if d.get("kind") == self.t.plabel("decision", "system_task_silent") and d.get("task") == refws])
            self.assertEqual(self.t.load(ws["id"])["posted"], 1)

            wsc = self.delivery(title="看门狗定时完成", schedule="proj#S4")
            refwsc = self.t.ref(wsc)
            self.t.event(wsc["id"], "done", "结论：做完了 WATCH-SCHED-1\n\n多屏细节 WATCH-SCHED-DETAIL-1")
            self.e.sent.clear(); self.e.tick()
            msgs = self.sent_texts(refwsc)
            self.assertEqual(len(msgs), 1, self.e.sent)
            self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
            self.assertIn("WATCH-SCHED-1", msgs[0]); self.assertIn("/task " + refwsc, msgs[0])
            self.assertNotIn("WATCH-SCHED-DETAIL-1", msgs[0])
            self.assertFalse([d for d in self.e.decisions() if d.get("kind") == self.t.plabel("decision", "system_task_silent") and d.get("task") == refwsc])

            wd = self.delivery(title="看门狗交付完成")
            refwd = self.t.ref(wd)
            self.t.event(wd["id"], "done", "做完了 WATCH-DONE-1")
            self.e.sent.clear(); self.e.tick()
            msgs = self.sent_texts(refwd)
            self.assertEqual(len(msgs), 1, self.e.sent)
            self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
            self.assertIn("WATCH-DONE-1", msgs[0]); self.assertIn("/task " + refwd, msgs[0])

            wg = self.e.task(title="看门狗群里失败", status="running", origin={"channel": "feishu", "chat_id": "oc_g", "chat_type": "group", "message_id": "om_wg", "key": "grp:oc_g"})
            refwg = self.t.ref(wg)
            self.t.inbox_add(wg["id"], "主人", True, "群里未读指令", kind="指令")
            self.t.event(wg["id"], "failed", "结论：BLOCKED（测试挂了 WATCH-GROUP-FAIL-1）")
            self.e.sent.clear(); self.e.tick()
            msgs = self.sent_texts(refwg)
            self.assertEqual(len(msgs), 1, self.e.sent)
            self.assertIn("<at ", msgs[0]); self.assertIn("在群里回复", msgs[0]); self.assertIn("WATCH-GROUP-FAIL-1", msgs[0])
            self.assertLessEqual(len(msgs[0].splitlines()), 3, msgs[0])
        finally:
            self.b.RELAY_ON = orig_on

    def test_unspoken_chat_done_uses_brief_while_synthetic_and_subordinate_schedule_stay_verbatim(self):
        """chat=True 且带 unspoken 的 done 走精简回执；无 unspoken 的合成事件与下级定时汇报唤醒轮仍原样；failed 不降级。"""
        t = self.running()
        raw = "结论：做完了 UNSPOKEN-1\n\n多屏细节不该原样发出 UNSPOKEN-DETAIL-1"
        action, brief, reason = self.b.human_event_action(t, {"kind": "done", "text": raw, "body": raw, "unspoken": True}, member_display="Max")
        self.assertEqual((action, reason), ("brief", ""))
        self.assertLessEqual(len(brief.splitlines()), 3, brief)
        self.assertIn("UNSPOKEN-1", brief); self.assertIn("/task " + self.t.ref(t), brief)
        self.assertNotIn("UNSPOKEN-DETAIL-1", brief)
        self.e.sent.clear()
        self.finish_event(t, "done", raw, unspoken=True)
        got = [x for x in self.dms() if "UNSPOKEN-1" in x]
        self.assertEqual(len(got), 1, self.dms())
        self.assertLessEqual(len(got[0].splitlines()), 3, got[0])
        self.assertNotIn("UNSPOKEN-DETAIL-1", got[0])
        # 无 unspoken 的 chat=True 合成事件（下级定时汇报唤醒负责人轮同形）仍走 verbatim
        t2 = self.e.task(member="Max", thing="成员-Max", title="合成对话", status="running")
        self.t.update(t2["id"], chat=True); t2 = self.t.load(t2["id"])
        raw2 = "结论：做完了 SYNTH-1\n\n细节 SYNTH-DETAIL-1"
        action2, text2, reason2 = self.b.human_event_action(t2, {"kind": "done", "text": raw2, "body": raw2})
        self.assertEqual((action2, text2, reason2), ("verbatim", "", ""))
        self.e.sent.clear()
        self.finish_event(t2, "done", raw2)
        got2 = [x for x in self.dms() if "SYNTH-1" in x]
        self.assertEqual(len(got2), 1, self.dms())
        self.assertIn("SYNTH-DETAIL-1", got2[0])
        action3, text3, reason3 = self.b.human_event_action(t2, {"kind": "failed", "text": raw2, "body": raw2, "unspoken": True})
        self.assertEqual((action3, text3, reason3), ("verbatim", "", ""))

    def test_subordinate_reply_sent_dedup_only_for_current_turn_and_after_handover(self):
        """下级 reply 写入上级收件箱并记 reply_sent；本轮 done 不再重复投递，跨 turn / 早于 handover.at 的旧 reply_sent 不误跳过。"""
        self.member("Bob", parent="Max")
        mt = self.e.task(member="Max", thing="成员-Max", title="负责人对话", status="running")
        self.t.update(mt["id"], chat=True); mt = self.t.load(mt["id"])
        bt = self.delivery(who="Bob", title="下级显式回复")
        self.t.update(bt["id"], turn=2); bt = self.t.load(bt["id"])
        res = self.cmd(bt, "reply", "--text", "下级结论 SUB-REPLY-1 `[收到 i1]`")
        self.assertTrue(res["ok"], res)
        rs = self.t.load(bt["id"]).get("reply_sent")
        self.assertEqual(rs["turn"], 2); self.assertGreater(rs["at"], 0)
        inbox = self.t.inbox_items(mt["id"])
        self.assertTrue([x for x in inbox if "SUB-REPLY-1" in x["text"]], inbox)
        self.finish_event(bt, "done", "原始施工日志 SUB-DONE-1")
        self.assertFalse([x for x in self.t.inbox_items(mt["id"]) if "SUB-DONE-1" in x["text"]], self.t.inbox_items(mt["id"]))
        skip = self.t.plabel("decision", "explicit_direct_skip")
        self.assertTrue([d for d in self.e.decisions() if d.get("kind") == skip and d.get("task") == self.t.ref(bt) and d.get("member") == "Bob"])
        self.assertTrue([r for r in self.b.cc_rows() if r["who"] == "Bob" and r["dir"] == "→" + skip and self.t.tr("receipt.cc_silent", ref=self.t.ref(bt)) in r["text"]])
        delivered = lambda mark: any(mark in x["text"] for x in self.t.inbox_items(mt["id"]))
        # 未 reply 的下级 done 仍正常投递上级
        bt2 = self.delivery(who="Bob", title="下级未回复")
        self.t.update(bt2["id"], turn=2); bt2 = self.t.load(bt2["id"])
        self.finish_event(bt2, "done", "原始施工日志 SUB-DONE-2")
        self.assertTrue(delivered("SUB-DONE-2"))
        # 跨 turn 的旧 reply_sent 不误跳过
        bt3 = self.delivery(who="Bob", title="跨轮旧回复")
        self.t.update(bt3["id"], turn=3, reply_sent={"turn": 2, "at": time.time()}); bt3 = self.t.load(bt3["id"])
        self.finish_event(bt3, "done", "原始施工日志 SUB-DONE-3")
        self.assertTrue(delivered("SUB-DONE-3"))
        # 早于 handover.at 的旧 reply_sent 不误跳过
        bt4 = self.delivery(who="Bob", title="交接前旧回复")
        self.t.update(bt4["id"], turn=2, handover={"from": "agy", "to": "claude", "at": time.time() + 1000},
                      reply_sent={"turn": 2, "at": time.time()})
        bt4 = self.t.load(bt4["id"])
        self.finish_event(bt4, "done", "原始施工日志 SUB-DONE-4")
        self.assertTrue(delivered("SUB-DONE-4"))

    def test_member_say_drains_pending_outbox_slow_row_then_skips_original_done(self):
        """慢行 act 在 reply 之前：outbox_has_pending_reply 只读为真且不改 off；member_say 异步起慢行并消费 reply 后显式直达跳过（慢行不丢、reply 不双发、原始 done 不喷出）。"""
        act_dir = self.e.inst / "actions"; act_dir.mkdir(exist_ok=True)
        (act_dir / "fix.json").write_text(json.dumps({"script": "true", "params": {}, "category": "修补"}, ensure_ascii=False), encoding="utf-8")
        TB.edit_member(self.t, "Max", perms={"read": [], "tools": ["Read", "Grep", "Glob", "Bash"], "mcp": [], "devices": [], "actions": ["fix"], "to": "主人"},
                       approved={"read": [], "mcp": [], "devices": [], "actions": ["fix"]})
        t = self.delivery(who="Max", title="慢行先到", status="running")
        self.t.update(t["id"], turn=2); t = self.t.load(t["id"])
        d = self.t.tdir(t["id"])
        rid_act, rid_reply = "a" * 32, "b" * 32
        with open(os.path.join(d, "outbox.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"op": "act", "name": "fix", "params": {}, "rid": rid_act}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"op": "reply", "text": "慢行后的回复 SLOW-REPLY-1 `[收到 i1]`", "rid": rid_reply}, ensure_ascii=False) + "\n")
        self.assertTrue(self.t.outbox_has_pending_reply(t["id"]))
        self.assertFalse(os.path.exists(os.path.join(d, "outbox.off")), "只读探测不改 outbox.off")
        self.e.sent.clear()
        ev = {"kind": "done", "text": "原始施工日志 SLOW-DONE-1", "body": "原始施工日志 SLOW-DONE-1", "note": ""}
        self.assertTrue(self.b.member_say(t, ev, 0))
        ack_path = os.path.join(d, "outbox.ack.jsonl")
        def acked():
            if not os.path.exists(ack_path): return False
            with open(ack_path, encoding="utf-8") as f: return any(json.loads(x).get("rid") == rid_act for x in f if x.strip())
        TB.wait_until(self, acked, timeout=10, msg="慢行 act 没有回执")
        with open(ack_path, encoding="utf-8") as f: acks = [json.loads(x) for x in f if x.strip()]
        self.assertTrue(next(a for a in acks if a["rid"] == rid_act)["ok"], acks)
        self.assertTrue(next(a for a in acks if a["rid"] == rid_reply)["ok"], acks)
        recs = [r for r in self.t.dl.load(self.me) if r.get("direct") and "SLOW-REPLY-1" in r.get("text", "")]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["text"], "慢行后的回复 SLOW-REPLY-1")
        self.assertEqual(recs[0].get("via"), self.t.dl.DIRECT_SEND_VIA)
        self.assertFalse(recs[0].get("svc"))
        self.assertEqual(self.t.load(t["id"])["reply_sent"]["turn"], 2)
        self.assertFalse(self.t.outbox_has_pending_reply(t["id"]))
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if "SLOW-REPLY-1" in x]), 1, self.dms())
        self.assertFalse([x for x in self.dms() if "SLOW-DONE-1" in x], self.dms())
        self.assertTrue([x for x in self.e.decisions() if x.get("kind") == self.t.plabel("decision", "explicit_direct_skip") and x.get("task") == self.t.ref(t)])

    def test_member_say_upper_retired_falls_back_before_reply_sent_dedup(self):
        """上级已退场：本轮 reply_sent 即使已写，member_say 也先判上级不在岗返回 False 回退主控，原始汇报不丢。"""
        self.member("Bob", parent="Max")
        mt = self.e.task(member="Max", thing="成员-Max", title="负责人对话", status="running")
        bt = self.delivery(who="Bob", title="上级退场")
        self.t.update(bt["id"], turn=2, reply_sent={"turn": 2, "at": time.time()}); bt = self.t.load(bt["id"])
        TB.edit_member(self.t, "Max", status="retired")
        orig = self.t.members.dest_of
        self.t.members.dest_of = lambda tk, m: "Max"
        self.addCleanup(setattr, self.t.members, "dest_of", orig)
        ev = {"kind": "done", "text": "原始施工日志 RETIRED-1", "body": "原始施工日志 RETIRED-1", "note": ""}
        self.assertFalse(self.b.member_say(bt, ev, 0), "上级不在岗：不按 reply_sent 静默跳过")
        n0 = len(self.e.streams)
        self.finish_event(bt, "done", "原始施工日志 RETIRED-1")
        self.assertGreater(len(self.e.streams), n0, "回退主控，汇报不丢")
        self.assertTrue(any("RETIRED-1" in s["prompt"] for s in self.e.streams[n0:]), self.e.streams[n0:])
        self.assertFalse([x for x in self.t.inbox_items(mt["id"]) if "RETIRED-1" in x["text"]])

    def test_member_say_upper_retired_after_reply_falls_back_to_controller(self):
        """reply 时上级在岗并已写 reply_sent，收尾前上级退场：member_say 先判不在岗返回 False，回退主控不丢汇报。"""
        self.member("Bob", parent="Max")
        mt = self.e.task(member="Max", thing="成员-Max", title="负责人对话", status="running")
        bt = self.delivery(who="Bob", title="回复后上级退场")
        self.t.update(bt["id"], turn=2); bt = self.t.load(bt["id"])
        res = self.cmd(bt, "reply", "--text", "下级结论 AFTER-REPLY-1 `[收到 i1]`")
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.t.load(bt["id"])["reply_sent"]["turn"], 2)
        self.assertTrue([x for x in self.t.inbox_items(mt["id"]) if "AFTER-REPLY-1" in x["text"]])
        TB.edit_member(self.t, "Max", status="retired")
        orig = self.t.members.dest_of
        self.t.members.dest_of = lambda tk, m: "Max"
        self.addCleanup(setattr, self.t.members, "dest_of", orig)
        n0 = len(self.e.streams)
        self.finish_event(bt, "done", "原始施工日志 AFTER-DONE-1")
        self.assertGreater(len(self.e.streams), n0, "上级收尾前退场：回退主控，汇报不丢")
        self.assertTrue(any("AFTER-DONE-1" in s["prompt"] for s in self.e.streams[n0:]), self.e.streams[n0:])

    def test_direct_member_reply_via_cli_strips_mark_and_suppresses_done(self):
        """直属成员经 tasks.py reply 落 direct（via=direct_send、svc=False、署成员名、剥反引号标记），收尾 done 命中 explicit_direct_skip 零双发。"""
        t = self.delivery(who="Max", title="直属显式回复")
        self.t.update(t["id"], turn=2); t = self.t.load(t["id"])
        res = self.cmd(t, "reply", "--text", "直属结论 OWNER-REPLY-1 `[收到 i1]`")
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.t.load(t["id"])["reply_sent"]["turn"], 2)
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if "OWNER-REPLY-1" in x]), 1, self.dms())
        rec = next(r for r in self.t.dl.load(self.me) if r.get("direct") and "OWNER-REPLY-1" in r.get("text", ""))
        self.assertEqual(rec["text"], "直属结论 OWNER-REPLY-1")
        self.assertEqual(rec.get("via"), self.t.dl.DIRECT_SEND_VIA)
        self.assertFalse(rec.get("svc"))
        self.assertEqual(rec["from"].get("member"), "Max")
        self.e.sent.clear()
        self.finish_event(t, "done", "原始完成日志 OWNER-DONE-1")
        self.assertEqual(len([x for x in self.dms() if "OWNER-REPLY-1" in x]), 0, self.dms())
        self.assertFalse([x for x in self.dms() if "OWNER-DONE-1" in x], self.dms())
        self.assertEqual(len([r for r in self.t.dl.load(self.me) if r.get("direct") and "OWNER-REPLY-1" in r.get("text", "")]), 1)
        self.assertTrue([x for x in self.e.decisions() if x.get("kind") == self.t.plabel("decision", "explicit_direct_skip") and x.get("task") == self.t.ref(t)])

if __name__ == "__main__":
    unittest.main()
