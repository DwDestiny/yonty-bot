"""个人场景菜谱的端到端验收：照 gmail-summary 菜谱抽出的命令，在主人私聊那一轮里真跑 tasks.py；
定时到点后假智能体真跑一轮，结果回主人私聊；先挂定时后批权限的，批完下一次运行也带 Gmail MCP；照收掉命令停定时、退成员。

Input:  test_scenario_day.Day 的临时实例（假 IM 是 npm 形态的假 lark-cli，假智能体是假 Claude）；app/docs-agent/recipes/gmail-summary.md
Output: unittest 结果
Pos:    tests/ 下的验收测试，只按菜谱和公开入口写；不联网，不跑真的智能体
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recipe_commands as RC  # noqa: E402
import test_scenario_day as DAY  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
GMAIL = ROOT / 'app' / 'docs-agent' / 'recipes' / 'gmail-summary.md'


class GmailRecipeDay(DAY.Day):
    """照菜谱命令办事的场景底座。本身没有测试。"""

    def commands(self, tag):
        return [c for c in RC.commands_in(GMAIL) if c.tag == tag]

    def values(self, name, ref=''):
        return {'<仓库>': str(self.e.repo), '<成员>': name, '<智能体>': 'claude', '<GmailMCP>': 'gmail',
                '<时间>': 'cron 20 8 * * *', '<触发器编号>': ref}

    def run_recipe(self, cmds, values):
        """主控在主人私聊这一轮里逐条跑菜谱命令。返回每条 tasks.py 的 JSON 回执。"""
        calls = []
        for c0 in cmds:
            c = RC.substituted(c0, values)
            calls.append((list(c.argv), c.stdin))
        self.turns([('好，照菜谱办。', calls)])
        n0 = len(self.outs)
        self.say('照 Gmail 摘要菜谱办')
        got = self.outs[n0:]
        self.assertEqual(len(got), len(calls), '这一轮跑的命令数不对')
        recs = []
        for r in got:
            lines = [x for x in r.stdout.splitlines() if x.strip()]
            self.assertTrue(lines, r.stderr)
            recs.append(json.loads(lines[-1]))
        return recs

    def approve(self, rec):
        m = re.search(r'权限请求\s*(p\d+)', rec.get('msg') or '')
        self.assertTrue(m, '建成员要提出 MCP 权限请求：' + json.dumps(rec, ensure_ascii=False))
        n0 = len(self.owner_saw())
        self.say('/allow ' + m.group(1))
        self.assertTrue(any('批了' in x for x in self.owner_saw()[n0:]), self.owner_saw()[n0:])

    def schedule_of(self, name):
        rows = [x for x in self.t._mod('scheduler').all_() if x.get('member') == name]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def fire_once(self, name):
        """把这个成员的定时任务拨到点：服务建一次运行；返回任务记录。"""
        sch = self.t._mod('scheduler')
        sc = self.schedule_of(name)
        sc['next'] = time.time() - 1
        sch.save(sc)
        alerts = sch.tick(self.t._me(), now=time.time() + 5)
        self.assertEqual(alerts, alerts and [], '到点开不了工：' + json.dumps(alerts, ensure_ascii=False))
        rows = [x for x in self.t.all_tasks() if x.get('schedule') == sc['ref'] and x.get('member') == name]
        self.assertEqual(len(rows), 1, self.table())
        return rows[0], sc

    def task_scope(self, task):
        return json.loads(Path(self.t.load(task['id'])['scope']).read_text(encoding='utf-8'))

    def finish_run(self, task, text):
        """这次定时运行真跑到假 Claude，交回 text；run() 和服务的 outbox_tick 并发（不然交回的发件箱没人收），后台节拍后主人应在私聊看到。"""
        self.script_reply(task['id'], text)
        box = {}
        rt = threading.Thread(target=lambda: box.setdefault('done', self.run_task(task)), daemon=True)
        rt.start(); t0 = time.time()
        while rt.is_alive() and time.time() - t0 < 45:
            self.t.outbox_drain(task['id'])
            time.sleep(0.05)
        rt.join(5)
        self.t.outbox_drain(task['id'])
        self.assertFalse(rt.is_alive(), f'定时任务没在 50 秒里跑完：{self.t.events(task["id"])}')
        done = box['done']
        self.assertEqual(done['status'], 'done', self.t.events(task['id']))
        n0 = len(self.owner_saw())
        self.beat(4)
        return self.owner_saw()[n0:]

    def cleanup_recipe(self, name, ref):
        recs = self.run_recipe(self.commands('bash-cleanup'), self.values(name, ref))
        self.assertTrue(all(r.get('ok') for r in recs), recs)
        sc = self.t._mod('scheduler').by_ref(ref)
        self.assertEqual(sc['status'], 'stopped')
        m = self.t.members.get(self.t._me(), name)
        self.assertTrue(not m or m.get('status') != 'active', m)

    def build_member(self, name):
        recs = self.run_recipe(self.commands('bash-setup-1'), self.values(name))
        self.assertEqual(len(recs), 1, recs)
        self.assertTrue(recs[0].get('ok'), recs)
        return recs[0]

    def add_trigger(self, name):
        recs = self.run_recipe(self.commands('bash-setup-2'), self.values(name))
        self.assertEqual(len(recs), 1, recs)
        self.assertTrue(recs[0].get('ok'), recs)
        return self.schedule_of(name)


class GmailRecipeFlow(GmailRecipeDay):
    def test_docs_reads_one_recipe_level_and_refuses_traversal(self):
        r = self.e.cli('docs', 'recipes/gmail-summary')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Gmail', r.stdout)
        for topic in ('recipes/../主控', 'recipes/x/y', '../app/docs-agent/主控'):
            bad = self.e.cli('docs', topic)
            self.assertIn('没有“', bad.stdout + bad.stderr, topic)
            self.assertNotIn('主控常用的命令', bad.stdout + bad.stderr)

    def test_approved_then_scheduled_run_has_gmail_and_reports_to_owner(self):
        name = '邮差甲'
        rec = self.build_member(name)
        self.approve(rec)
        sc = self.add_trigger(name)
        task, _sc = self.fire_once(name)
        self.assertIn('gmail', self.task_scope(task).get('mcp') or [])
        seen = self.finish_run(task, 'Gmail摘要好了：两封重要邮件。')
        self.assertTrue(any('Gmail摘要好了：两封重要邮件。' in x for x in seen), seen)
        self.cleanup_recipe(name, sc['ref'])

    def test_schedule_added_before_approval_uses_gmail_after_approval(self):
        name = '邮差乙'
        rec = self.build_member(name)
        sc = self.add_trigger(name)   # 先挂定时：这一刻 Gmail MCP 还没批，旧毛病是范围永远冻结在这里
        self.assertNotIn('gmail', json.loads(Path(sc.get('scope') or os.path.join(self.t._mod('scheduler').DIR, str(sc['id']), 'scope.json')).read_text(encoding='utf-8')).get('mcp') or [])
        self.approve(rec)
        task, _sc = self.fire_once(name)
        self.assertIn('gmail', self.task_scope(task).get('mcp') or [], '批准后下一次定时运行要带上 Gmail MCP')
        seen = self.finish_run(task, '批后的Gmail摘要好了。')
        self.assertTrue(any('批后的Gmail摘要好了。' in x for x in seen), seen)
        self.cleanup_recipe(name, sc['ref'])


if __name__ == '__main__': unittest.main()
