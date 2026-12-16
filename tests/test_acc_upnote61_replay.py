"""验收 r1-662f4d28 回放：升级回执的旧提交号和跨 harness 一次性说明（分支 factory/upnote61）。

Input:  test_accept_flow.Inst 的临时实例（Claude、systemd、lark-cli、wecom-cli 都是假的）；state/upgrade.json 放真升级单元形状的记录
Output: unittest 结果（prev 不是字符串时回执写成旧提交号那条是红测试，其余是已通过的回放）
Pos:    验收人写的测试，负责人不要改。证据在验收工作树的 _tmp/evidence/
"""
import json, os, sys, time, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

NEW = '2a16370bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
NEW_SHORT = NEW[:7]
A66 = 'a66f72b26ebd16a75d722a27a84b59eb60840aec'
ORIGIN = {'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up', 'chat_type': 'p2p', 'sender_id': A.OWNER}


class ReceiptShapes(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b
        self.b.META.update(version='6.0.0', builds=24, commit=NEW)

    def tick(self, **up):
        s = dict(status='done', requested=time.time(), updated=time.time(), origin=ORIGIN, agents_probed=True); s.update(up)
        self.b.save(self.b.UPGRADE_FILE, s)
        n = len(self.e.sent); self.b.upgrade_tick(); self.e.drain()
        return '\n'.join(str(x[2]) for x in self.e.sent[n:] if x[0] == 'reply')

    def base(self, **kw):
        d = {'from': '6.0.0', 'to': '6.0.0', 'to_builds': 24, 'to_commit': NEW, 'old': NEW, 'new': NEW}
        d.update(kw); return d

    def test_prev_release_name_short_long_and_same_as_new(self):
        text = self.tick(**self.base(prev='releases/0081-' + A66))
        self.assertIn('升级好了：从 6.0.0（a66f72b） 升到 6.0.0 之后第 24 次更新（2a16370）', text)
        for prev in (None, '', 'current', 'releases/0081-v6.0.0', 'releases/0081-2a1637', 'releases/0081-' + NEW, 'releases/0081-' + NEW_SHORT):
            text = self.tick(**self.base(prev=prev))
            self.assertIn('升级好了：从 6.0.0 升到 6.0.0 之后第 24 次更新（2a16370）', text, repr(prev))
            self.assertEqual(text.count('2a16370'), 1, repr(prev))
        # old 短提交号和长提交号混着：等于 new 的不当旧提交号；不等于 new 的照用
        for old in (NEW, NEW_SHORT):
            text = self.tick(**self.base(old=old))
            self.assertIn('升级好了：从 6.0.0 升到 6.0.0 之后第 24 次更新（2a16370）', text, repr(old))
            self.assertEqual(text.count('2a16370'), 1, repr(old))
        for old in (A66, A66[:7]):
            self.assertIn('升级好了：从 6.0.0（a66f72b） 升到 6.0.0 之后第 24 次更新（2a16370）', self.tick(**self.base(old=old)), repr(old))

    def test_prev_that_is_not_a_string_is_ignored(self):
        """prev 不是字符串（数字、列表、对象）时取不到旧提交号：只写版本号，不能把数字 1234567 当短提交号写进回执。"""
        for prev in (1234567, ['releases/0081-' + A66], {'release': 'releases/0081-' + A66}):
            text = self.tick(**self.base(prev=prev))
            self.assertIn('升级好了：从 6.0.0 升到 6.0.0 之后第 24 次更新（2a16370）', text, repr(prev))
            self.assertNotIn('1234567', text, repr(prev))
            self.assertEqual(text.count('2a16370'), 1, repr(prev))

    def test_cross_harness_note_only_from_before_5_4_1(self):
        rows = self.b.tasks.members.rows
        try:
            for frm, want in (('5.3.2', True), ('5.4.0', True), ('5.4.1', False), ('6.0.0', False), (None, True), ('', True), ('old', True)):
                calls = []
                def rows_spy(tk, strict=False, calls=calls):
                    calls.append(tk); return [('m1', {'name': '小张', 'approved': {'read': ['/shared']}})]
                self.b.tasks.members.rows = rows_spy
                d = self.base(to='6.0.0', old=A66)
                d['from'] = frm
                if frm is None: d.pop('from')
                text = self.tick(**d)
                self.assertEqual('已批项目外权限现在跨 harness 有效' in text, want, frm)
                self.assertEqual('小张' in text, want, frm)
                self.assertEqual(bool(calls), want, frm)
            def rows_broken(tk, strict=False): raise OSError('members.json unreadable')
            self.b.tasks.members.rows = rows_broken
            text = self.tick(**self.base(**{'from': '5.4.0', 'old': A66}))
            self.assertIn('这次列不全', text)
            calls = []
            def rows_would_count(tk, strict=False): calls.append(tk); raise OSError('members.json unreadable')
            self.b.tasks.members.rows = rows_would_count
            text = self.tick(**self.base(**{'from': '5.4.1', 'old': A66}))
            self.assertNotIn('这次列不全', text)
            self.assertEqual(calls, [])
        finally:
            self.b.tasks.members.rows = rows


if __name__ == '__main__':
    unittest.main()
