"""验收回放（gitcfg61）：范围文件删了、坏了、没权限读时，带限定 shell 的任务要在开工前拒掉，不能先发开工再失败。

Input:  test_accept_flow.Inst 的临时实例；假 Claude、假 IM；不联网、不跑真智能体
Output: unittest 结果（当前产品代码下应红：任务先发出 start 事件，随后才以“定时任务要在沙箱里跑……”失败）
Pos:    tests/ 下的验收回放测试；按任务书约定写，只读公开任务记录和事件，不改产品代码
"""
import json
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class ScopeBrokenRefusalReplay(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)

    def add_qualified_task(self, name):
        t = self.e.t
        ctx = {'by': '验收', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = t.members.command(t._me(), 'member', dict(
            do='add', name=name, repo=str(self.e.repo), intro='验收成员', objective='把活做好',
            tools=['Read', 'Bash(git:*)']), ctx)
        self.assertTrue(ok, msg)
        m = t.members.get(t._me(), name)
        sp = t.members.scope_file(t._me(), m)
        n = t.create(title='范围坏了也要拒开工', repo=str(self.e.repo), brief='b', status='running', turn=1,
                     requester={'channel': 'feishu', 'id': A.OWNER, 'name': '小王', 'owner': True},
                     origin={'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_s'})['id']
        t.update(n, member=name, scope=sp, scope_kind='task', scope_member=name)
        return n, Path(sp)

    def test_corrupt_missing_or_unreadable_scope_refuses_before_start(self):
        for how in ('corrupt', 'missing', 'unreadable'):
            with self.subTest(how=how):
                n, sp = self.add_qualified_task({'corrupt': '坏员', 'missing': '缺员', 'unreadable': '拒读员'}[how])
                if how == 'corrupt':
                    sp.write_text('{bad json', encoding='utf-8')
                elif how == 'missing':
                    sp.unlink()
                else:
                    sp.chmod(0)
                    self.addCleanup(lambda p=sp: p.chmod(stat.S_IRUSR | stat.S_IWUSR))
                self.e.t.run(n)
                evs = self.e.t.events(n)
                self.assertEqual(self.e.t.load(n)['status'], 'failed', evs)
                kinds = [x.get('kind') for x in evs]
                self.assertNotIn('start', kinds, '范围文件读不了要拒开工，不能先发开工事件：' + json.dumps(evs, ensure_ascii=False))
                last = evs[-1].get('text') or ''
                self.assertIn('范围', last, '失败回执要说清是范围文件读不了：' + last)
                self.assertNotIn('定时任务', last, '成员任务的范围坏了，不能误写成定时任务要在沙箱里跑：' + last)


if __name__ == '__main__':
    unittest.main()
