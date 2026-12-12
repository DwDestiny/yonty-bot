"""验收回放（enfixb-acc3，复验）：任务带自动评审、成员交回时工作树还有没提交的改动——
上级收件箱的服务注里要有评审贴评论的结果和代交的提交号，“服务注”只包一层，不对上级说“你”。

ctl 开不了自动评审（功能地图明列“PR 自动评审”没进地图、ctl 没开关），所以回放走到 tasks_run 那段，
再照真实节拍把事件投递到上级收件箱核。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 lark）；项目主负责人“负责人”名下的下级“小乙”
Output: unittest 结果，标准输出里带事件的服务注和上级收件箱那一行
Pos:    tests/ 下的验收回放，可反复跑
"""
import json, os, sys, unittest, uuid
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402,F401
from test_upward_relay import Base, SUB  # noqa: E402

HB = ('import subprocess\nhb = lambda v, s: subprocess.run([sys.executable, os.path.join(os.path.dirname(os.environ["FCB_CONFIG"]), "tasks.py"), "handback", "--verdict", v], input=s, text=True, capture_output=True)\n')


class ReviewAndHandbackNoteReachLeadInbox(Base):
    def test_review_result_and_auto_commit_note_in_lead_inbox_single_wrap(self):
        fake = ('open("notes.md", "w").write("x\\n")\n'   # 写了不提交
                + HB + 'hb("done", "评完了")\n'
                'print(json.dumps({"type": "result", "result": "评完了", "is_error": False, "total_cost_usd": 0.1}))\n')
        bindir = Path(self.e.inst) / ('bin_' + uuid.uuid4().hex[:6]); bindir.mkdir()
        f = bindir / 'claude'
        f.write_text('#!/usr/bin/env python3\nimport json, sys, os\n' + fake); f.chmod(0o755)
        n = self.work(SUB, verify='test -f notes.md', review={'key': 'repo#1', 'from': 'a' * 40, 'head': 'b' * 40, 'number': 1, 'slug': 'o/r'})['id']
        old = os.environ['PATH']; os.environ['PATH'] = f'{bindir}:{old}'
        try: self.t.run(n)
        finally: os.environ['PATH'] = old
        t = self.t.load(n)
        self.assertEqual(t['status'], 'done', self.t.events(n))
        ev = self.t.events(n)[-1]
        print('\nEVENT_NOTE:', ev.get('note'))
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        hits = [i for i in self.lead_items() if '评完了' in i['text']]
        print('LEAD_INBOX:', json.dumps(hits, ensure_ascii=False))
        self.assertTrue(hits, self.lead_items())
        text = hits[0]['text']
        self.assertIn('评审意见', text, '上级收件箱的服务注里要有评审贴评论的结果')
        self.assertIn('成员没提交的改动服务已代为提交（提交 ', text, '代交的注要带提交号到上级收件箱')
        self.assertNotIn('替你', text, '不对上级说“你”')
        self.assertEqual(text.count('服务注'), 1, '服务注只包一层')


if __name__ == '__main__':
    unittest.main()
