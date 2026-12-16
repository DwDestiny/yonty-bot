"""验收回放（r2-a6a587cf）：往公开仓库建合并请求时扫私人信息——服务自动替换名字套名字、沙箱分段扫描的写入顺序。

Input:  临时实例（tasks.py 与平台适配器）、假 gh/git、名字和 ID 全是编的
Output: unittest 结果（在当前实现上应为红：下面是本轮验收复现出的问题）
Pos:    tests/ 下的验收回放测试，只按用户能碰到的入口写：服务替成员收尾自动建（tasks.agent_publish -> create_mr(auto=True)）、
        成员在沙箱里跑 tasks.py mr（create_mr 分段发扫描请求）
"""
import os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_platforms as TP  # noqa: E402

CLEAN = '结论：PASS\n\n改动说明。'


class AutoReplaceNestedNamesReplay(TP.TasksCase):
    """服务自动建合并请求（agent_publish、云端收尾同一条 create_mr(auto=True)）：一个私人名字套在另一个里面时，替换后的正文要读得通。"""

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': '六七'})
        self.visibility('a/b', 'PUBLIC')
        st = self.inst / 'state'; st.mkdir(exist_ok=True)
        (st / 'private-names.json').write_text('{"people": ["沈六七"]}', encoding='utf-8')

    def test_longer_name_is_replaced_whole_when_owner_name_sits_inside_it(self):
        """主人真名“六七”是同事真名“沈六七”的一部分：正文里“报告人 沈六七”该换成“报告人 同事”，不能拼成“报告人 同事主人”。"""
        calls = self.gh_calls()
        out = self.t.agent_publish({'repo': str(self.repo), 'branch': 'bot/x-1', 'title': '标题'}, '报告人 沈六七\n')
        self.assertNotIn('六七', out)
        sent = [c['argv'] for c in calls() if c['argv'][:2] == ['pr', 'create']]
        self.assertEqual(len(sent), 1)
        argv = sent[0]
        body = argv[argv.index('--body') + 1]
        self.assertEqual(body, '报告人 同事\n', '名字套名字换出来的正文读不通：' + repr(body))

    def test_longer_colleague_name_is_not_replaced_as_owner_plus_suffix(self):
        """同事真名“沈六七的妹妹”里套着主人真名“沈六七”：整处该换成“同事”，不能留下“主人的妹妹”。"""
        cfg = self.inst / 'config.json'
        self.t = self.load({'owner_name': '沈六七'})
        (self.inst / 'state' / 'private-names.json').write_text('{"people": ["沈六七的妹妹"]}', encoding='utf-8')
        calls = self.gh_calls()
        self.t.agent_publish({'repo': str(self.repo), 'branch': 'bot/x-1', 'title': '标题'}, '报告人 沈六七的妹妹\n')
        argv = [c['argv'] for c in calls() if c['argv'][:2] == ['pr', 'create']][0]
        body = argv[argv.index('--body') + 1]
        self.assertEqual(body, '报告人 同事\n', '名字套名字换出来的正文读不通：' + repr(body))


class BoxScanPostsAllPartsBeforeWaitingReplay(TP.TasksCase):
    """沙箱里的 tasks.py mr 正文装不进发件箱一行：按段请求要全部写进去再一起等，不能写完第一段就等它回执。"""

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': '六七'})
        self.visibility('a/b', 'PUBLIC')

    def test_all_pieces_are_posted_before_the_first_wait(self):
        line = 'clean log line\n' * 4300   # 装不进发件箱一行，要切成两段以上
        events = []
        def post(_d, r, w=30):
            events.append(('post',)); return 'p%d' % sum(1 for e in events if e[0] == 'post')
        def wait_for(_d, rid, end):
            events.append(('wait', rid)); return {'ok': True, 'msg': ''}
        with mock.patch.object(self.t.outbox, 'in_box', return_value=7), \
             mock.patch.object(self.t.outbox, 'post', side_effect=post), \
             mock.patch.object(self.t.outbox, 'wait_for', side_effect=wait_for):
            self.assertEqual(self.t.create_mr(['--title', '大正文', '--body', line, '--repo', str(self.repo), '--branch', 'bot/x-1']), 'https://github.com/a/b/pull/12')
        posts = sum(1 for e in events if e[0] == 'post')
        self.assertGreater(posts, 1, '用的大正文没被切段，场景没走到')
        first_wait = next(i for i, e in enumerate(events) if e[0] == 'wait')
        self.assertEqual(sum(1 for e in events[:first_wait] if e[0] == 'post'), posts,
                         '分段扫描请求没有全部写进发件箱就等第一段回执（后面几段在第一段回话前根本没发）：' + repr(events))


if __name__ == '__main__':
    unittest.main()
