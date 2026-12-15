"""验收回放：撤掉的项目同名重建后，不能继承旧项目取项目外仓库的“总是允许”。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：授权绑“同一个项目”；产品明确允许同名重建，
        重建的是新项目，旧项目的组织授权不能盖到它。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fetchrepo import FetchAlwaysBase, git  # noqa: E402


class FetchAlwaysProjectReuseReplayTest(FetchAlwaysBase):
    """主人批给 victim 的组织授权，victim 撤掉又同名重建以后，第一个任务仍要重新问。"""

    def project_cmd(self, **req):
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': '小王',
                           'origin': {'channel': 'fake', 'key': 'p2p:fake_p', 'chat_type': 'p2p'}}}
        ok, msg = self.t.members.command(self.tk, 'project', req, ctx)
        self.assertTrue(ok, msg)
        return msg

    def test_recreated_project_does_not_inherit_the_withdrawn_projects_grant(self):
        victim = self.e.work / 'victim'
        git('clone', '-q', str(self.e.base / 'proj.git'), str(victim))
        self.e.seed_lead(victim, 'VictimLead')
        self.make_remote('github.com/other/lib.git')

        first = self.e.task(owner=False, repo=str(victim))
        self.task_fetch(first, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        self.assertEqual((self.ext(first) / 'a.txt').read_text(encoding='utf-8'), 'main\n', '预备条件：旧项目已经取到')
        self.t.update(first['id'], status='done', _force=True)

        msg = self.project_cmd(do='withdraw', project='victim', confirm=True)
        self.assertIn('同名重建', msg, '预备条件：产品明确允许同名重建，重建项目不是原来的项目')

        self.e.seed_lead(victim, 'VictimLead')
        second = self.e.task(owner=False, repo=str(victim))
        n = len(self.asks())
        out = self.task_fetch(second, 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n + 1,
                         f'同名重建的是新项目，不能继承撤掉项目的组织授权而不问主人：{out!r}')
        self.assertFalse(self.ext(second).exists(), '主人重新批准前不能落盘')


if __name__ == '__main__':
    unittest.main()
