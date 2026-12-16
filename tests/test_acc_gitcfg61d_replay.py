"""验收回放（gitcfg61d）：定时任务底稿范围文件坏了、删了、没权限读，到点不建任务并按类型说人话；按回执里的下一步
（主控用 tasks.py schedule --replace 整份重交）真能重写范围文件、恢复后照常开火。中英文各一遍。

Input:  test_ops_cmds.Harness 的临时实例（假 Claude 在一轮里真跑 tasks.py 命令）；假 IM；不联网、不跑真智能体。
Output: unittest 结果。
Pos:    tests/ 下的验收回放测试；按任务书约定写，只走用户路径（主人私聊发话、收件箱命令、后台节拍），不改产品代码。
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC  # noqa: E402


class _ScopeRecoverReplay:
    EN = False

    def args(self, replace=False):
        a = ['schedule', '--repo', str(self.e.repo), '--when', '每 30 分钟', '--name', 'bad-scope' if self.EN else '坏范围',
             '--title', 'bad-scope check' if self.EN else '坏范围巡检', '--read', str(self.e.repo),
             '--tools', 'Read Bash(git:*)', '--to', '主控']
        return a + (['--replace', 'proj#S1'] if replace else [])

    def replay(self):
        e, b, tk = self.e, self.b, self.t
        self.turns([('ok', [(self.args(), 'check once')])])
        self.say('create schedule' if self.EN else '建个定时任务')
        sp = Path(e.inst) / 'state' / 'schedules' / '1' / 'scope.json'
        self.assertTrue(sp.is_file(), e.sent)
        for how in ('corrupt', 'missing', 'unreadable'):
            with self.subTest(how=how):
                sp.chmod(0o644)
                if how == 'corrupt': sp.write_text('{bad json', encoding='utf-8')
                elif how == 'missing': sp.unlink()
                else: sp.chmod(0)
                scp = Path(e.inst) / 'state' / 'schedules' / '1.json'
                sc = json.loads(scp.read_text(encoding='utf-8')); sc['next'] = 1; sc['status'] = 'active'
                scp.write_text(json.dumps(sc, ensure_ascii=False), encoding='utf-8')
                before = {x['id'] for x in tk.all_tasks()}
                b.schedules_tick(); e.drain()
                self.assertEqual({x['id'] for x in tk.all_tasks()}, before, 'scope unreadable must not create a run task')
                msg = '\n'.join(str(x) for x in e.sent[-6:])
                if self.EN:
                    for word in ('The permission scope file of scheduled task proj#S1', str(sp), 'this run was not started and the schedule has been paused',
                                 'tasks.py schedule --replace proj#S1', '/schedule resume proj#S1'):
                        self.assertIn(word, msg, msg)
                    self.assertNotIn('ValueError', msg)
                else:
                    for word in ('定时任务 proj#S1', '权限范围文件读不了', str(sp), '这一轮没有开工，已先暂停',
                                 'tasks.py schedule --replace proj#S1', '/schedule resume proj#S1'):
                        self.assertIn(word, msg, msg)
                    self.assertNotIn('ValueError', msg)
                self.assertEqual((b.sch.by_ref('proj#S1') or {}).get('status'), 'paused')
                # 照下一步做：主控整份重交（--replace），范围文件重写，恢复后到点真能开火
                self.turns([('resubmitted', [(self.args(replace=True), 'check again')])])
                self.say('resubmit the schedule' if self.EN else '把定时任务整份重交一次')
                self.assertTrue(sp.is_file() and json.loads(sp.read_text(encoding='utf-8')).get('tools'))
                self.assertEqual((b.sch.by_ref('proj#S1') or {}).get('status'), 'active')
                sc = json.loads(scp.read_text(encoding='utf-8')); sc['next'] = 1; scp.write_text(json.dumps(sc, ensure_ascii=False), encoding='utf-8')
                b.schedules_tick(); e.drain()
                runs = [x for x in tk.all_tasks() if x.get('schedule') == 'proj#S1']
                self.assertTrue(runs, 'recovered schedule must create a run task at fire')
                for r in runs:
                    if r['status'] in ('approved', 'running'): tk.update(r['id'], status='cancelled')


class ScheduleScopeRecoverZhReplay(_ScopeRecoverReplay, OC.Harness):
    def test_broken_missing_unreadable_scope_pauses_and_replace_recovers(self): self.replay()


class ScheduleScopeRecoverEnReplay(_ScopeRecoverReplay, OC.Harness):
    EN = True
    CFG_PATCH = staticmethod(lambda c: c.update(language='en'))

    def test_broken_missing_unreadable_scope_pauses_and_replace_recovers(self): self.replay()


if __name__ == '__main__':
    import unittest
    unittest.main()
