"""验收回放（r4-3cbe3d2d）：往公开仓库建合并请求时扫私人信息——飞书 ID 紧挨中文。

Input:  临时实例（tasks.py 与平台适配器）、假 gh/git、名字和 ID 全是编的
Output: unittest 结果（在当前实现上应为红：下面是本轮验收复现出的问题）
Pos:    tests/ 下的验收回放测试，只按用户能碰到的入口写：成员自己跑 tasks.py mr（create_mr）、
        服务替成员收尾自动建（create_mr(auto=True)）。中文里不靠空格断词，
        “负责人是<ID> 已处理”这样的写法跟“负责人是 <ID> 已处理”是一回事。
"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_platforms as TP  # noqa: E402

FEISHU = 'ou' + '_8f2c1b4d6e90a7c1'   # 假飞书用户 ID 的样子


class IdGluedToChineseReplay(TP.TasksCase):
    """飞书 ID 前面紧挨中文（或后面紧跟中文）：成员那条该拦、服务自动那条该换掉 ID 且后面的正文不能丢。"""

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': '沈六七'})
        self.visibility('a/b', 'PUBLIC')
        st = self.inst / 'state'; st.mkdir(exist_ok=True)
        (st / 'private-names.json').write_text('{"people": ["尹二九"]}', encoding='utf-8')

    def _sent_body(self, calls):
        argv = [c['argv'] for c in calls() if c['argv'][:2] == ['pr', 'create']][0]
        return argv[argv.index('--body') + 1]

    def test_member_id_glued_after_chinese_is_refused(self):
        """成员自己建：正文里“负责人是<飞书 ID> 已处理”该按飞书 ID 拦下，不回显原话，平台没被叫去建。"""
        calls = self.gh_calls()
        with self.assertRaises(SystemExit) as c:
            self.t.create_mr(['--title', '构建失败', '--body', '负责人是' + FEISHU + ' 已处理\n',
                              '--repo', str(self.repo), '--branch', 'bot/x-1'])
        self.assertIn('正文第 1 行里有飞书 ID', c.exception.code)
        self.assertNotIn(FEISHU, c.exception.code)
        self.assertEqual([x for x in calls() if x['argv'][:2] == ['pr', 'create']], [])

    def test_auto_id_glued_after_chinese_is_cleaned_before_sending(self):
        """服务自动建：同样的正文进来，ID 要换成 <ID> 再发到平台，原文一字不剩。"""
        calls = self.gh_calls()
        self.t.create_mr(['--title', '构建失败', '--body', '负责人是' + FEISHU + ' 已处理\n',
                          '--repo', str(self.repo), '--branch', 'bot/x-1'], auto=True)
        body = self._sent_body(calls)
        self.assertNotIn(FEISHU, body, '带空格才认得的 ID 直接发到了公开仓库：' + repr(body))
        self.assertEqual(body, '负责人是<ID> 已处理\n')

    def test_auto_owner_name_glued_to_id_leaves_neither(self):
        """服务自动建：“<主人真名><飞书 ID>已处理”里两个都要换掉，不能只换前面那个名字、把 ID 原样发出去。"""
        calls = self.gh_calls()
        self.t.create_mr(['--title', '构建失败', '--body', '沈六七' + FEISHU + '已处理完成\n',
                          '--repo', str(self.repo), '--branch', 'bot/x-1'], auto=True)
        body = self._sent_body(calls)
        self.assertNotIn(FEISHU, body, '名字紧挨着的 ID 原样发到了公开仓库：' + repr(body))
        self.assertNotIn('沈六七', body)
        self.assertIn('已处理完成', body)

    def test_auto_text_after_a_glued_id_is_not_eaten(self):
        """服务自动建：“编号 <飞书 ID>已确认收到后续说明”换掉 ID 后，后面那句中文要留着，不能整句被吞成一个 <ID>。"""
        calls = self.gh_calls()
        self.t.create_mr(['--title', '构建失败', '--body', '编号 ' + FEISHU + '已确认收到后续跟进说明\n',
                          '--repo', str(self.repo), '--branch', 'bot/x-1'], auto=True)
        body = self._sent_body(calls)
        self.assertEqual(body, '编号 <ID>已确认收到后续跟进说明\n',
                         'ID 后面紧跟的中文被一起吞掉了：' + repr(body))


if __name__ == '__main__':
    unittest.main()
