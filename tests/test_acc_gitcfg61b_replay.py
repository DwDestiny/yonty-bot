"""验收回放（gitcfg61b）：定时任务的底稿范围文件坏了，到点开火时不能只抛原始 ValueError 把定时任务暂停。

Input:  test_accept_flow.Inst 的临时实例；假 Claude、假 IM；不联网、不跑真智能体。
Output: unittest 结果（当前产品代码下应红：scheduler.tick 返回“这一拍处理出错，已先暂停：ValueError…”，不是“定时任务范围文件读不了”的人话回执）。
Pos:    tests/ 下的验收回放测试；按任务书约定写，只读公开任务记录、事件和主人收到的消息，不改产品代码。
"""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

SCHED = """好，我来建。

[定时]
名字: 坏范围
仓库: {repo}
标题: 坏范围
时间表: 每 30 分钟
范围-读: {repo}
范围-工具: Read Bash(git:*)
发给: 主控
任务书:
读一遍看看。"""


class ScheduleCorruptScopeReplay(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)

    def test_corrupt_schedule_scope_at_fire_says_scope_unreadable_before_start(self):
        e = self.e
        e.deliver(e.ev('建个定时任务'), SCHED.format(repo=e.repo))
        files = sorted((e.inst / 'state' / 'schedules').glob('*.json'))
        self.assertEqual(len(files), 1, e.out())
        sc_path = files[0]
        sc = json.loads(sc_path.read_text(encoding='utf-8'))
        sp = e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        sp.write_text('{bad json', encoding='utf-8')
        sc['next'] = time.time() - 1
        sc_path.write_text(json.dumps(sc, ensure_ascii=False), encoding='utf-8')
        alerts = e.b.sch.tick(e.t._me(), now=time.time() + 5)
        tasks = e.t.all_tasks()
        self.assertFalse([t for t in tasks if t.get('schedule')], '范围文件坏了不能建出运行任务：' + json.dumps(tasks, ensure_ascii=False))
        text = '\n'.join(alerts) + '\n' + e.out()
        self.assertIn('权限范围文件读不了', text, '定时任务范围文件坏了要用人话说清是范围文件读不了：' + text)
        self.assertIn(str(sp), text, '要说清是哪个范围文件：' + text)
        self.assertIn('定时任务', text, '要按类型说是定时任务：' + text)
        self.assertNotIn('ValueError', text, '不能只把 Python 异常堆给主人：' + text)


if __name__ == '__main__':
    unittest.main()
