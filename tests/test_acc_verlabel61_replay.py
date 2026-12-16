"""验收 r2-63375d39 回放：没发版的更新也看得出升到了哪（分支 factory/verlabel61）。

Input:  test_accept_flow.Inst 的临时实例（Claude、systemd、lark-cli、wecom-cli 都是假的）；升级记录照抄 scripts/ci/linux_matrix.py
        真跑升级留下的 state/upgrade.json 的字段（旧版 upgrade.py 写的和带 builds 字段的两种）
Output: unittest 结果
Pos:    验收人写的测试，负责人不要改。证据在验收工作树的 _tmp/evidence/（receipts-run1*.json、rollback-run2.json）
"""
import json, os, sys, time, unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_hot_update as H  # noqa: E402

OLD_MAIN = '073e4d2075883eee402b8a4b390ff28f8e41cc69'   # origin/main 那次升级从哪来
NEW = 'f92836eddc93523f91930c544ab0cc22f2013507'        # 升到哪（builds 25）
ORIGIN = {'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up', 'chat_type': 'p2p', 'sender_id': A.OWNER}


def replies(e, n):
    e.drain()
    return '\n'.join(str(x[2]) for x in e.sent[n:] if x[0] == 'reply')


class OldRecordWithoutFrom(unittest.TestCase):
    """第一次升到带 builds 的那版，跑的还是旧 upgrade.py：记录里只有 to、commit、old、new，没有 from（矩阵种的记录就是这样）。
    约定 3：升级回执写清从哪到哪，没有旧值只写新的。"""

    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b
        self.b.META.update(version='6.0.0', builds=25, commit=NEW)

    def tick(self, **up):
        s = dict(requested=time.time(), updated=time.time(), **up); s['origin'] = ORIGIN
        self.b.save(self.b.UPGRADE_FILE, s)
        n = len(self.e.sent); self.b.upgrade_tick()
        return replies(self.e, n)

    def test_done_only_writes_the_new_value(self):
        text = self.tick(status='done', agents_probed=True, announced=True, **{'to': '6.0.0', 'commit': NEW[:10], 'old': OLD_MAIN, 'new': NEW})
        self.assertNotIn(' → ', text, text)
        self.assertIn('升级好了：6.0.0 之后第 25 次更新（f92836e）。', text)

    def test_announce_only_writes_the_new_value(self):
        text = self.tick(status='announce', announced=False, **{'to': '6.0.0', 'commit': NEW[:10], 'old': OLD_MAIN, 'new': NEW})
        self.assertNotIn(' → ', text, text)
        self.assertIn('测试过了，6.0.0 之后第 25 次更新（f92836e），马上重启', text)


class RollbackReceipt(H.Base):
    """新服务起不来、退回上一版以后发给主人的回执（test_hot_update.SwitchTest.test_unhealthy_goes_back_by_entry 的写法）：
    原因里不能带着没填的占位符（现在写着“新版本起不来，已回到原来的版本。\\n{} 下一步：…”）。
    记录里的 old、new 只能是占位值：upgrade.py 的 rollback() 会照着 old 对 meta["source"] 指的仓库 git reset --hard，
    夹具实例的 source 就是本仓库，写真提交号会把跑测试的工作树重置回去。"""

    def test_rollback_receipt_says_what_was_attempted(self):
        up = H.load_up(self.inst); restarts, health = [], [False, True]
        up.restart = lambda s: restarts.append(os.readlink(self.inst / 'current'))
        up.healthy = lambda *a, **k: health.pop(0) if health else True
        meta = json.loads((self.inst / 'yonty-bot.json').read_text()); prev = os.readlink(self.inst / 'current')
        f = Path(self.b.UPGRADE_FILE); f.parent.mkdir(exist_ok=True)
        s = dict(status='announce', token='t', announced=True, prev=prev, old='a', new='a', origin=ORIGIN,
                 **{'from': '6.0.0', 'to': '6.0.0'}, from_builds=25, to_builds=27)
        f.write_text(json.dumps(s)); up.backup(); up.switch(s, meta)
        self.assertEqual((json.loads(f.read_text())['status'], restarts[-1] == prev), ('rolled_back', True))
        n = len(self.e.sent); self.b.upgrade_tick()
        text = replies(self.e, n)
        self.assertIn('升级没成，已回滚', text)
        self.assertIn('从 6.0.0 之后第 25 次更新', text, text)
        self.assertIn('升到 6.0.0 之后第 27 次更新', text, text)


class FailureAndRollbackSayTarget(unittest.TestCase):
    """约定 3 管失败和回滚也一样：记录里有目标版时，主人不能只看到“没成/已回滚”和当前旧版，
    还得看得出这次本来要升到哪；没有旧值就只写目标新版。"""

    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b

    def current(self, version, builds=None, commit=''):
        self.b.META.update(version=version, commit=commit)
        if builds is None: self.b.META.pop('builds', None)
        else: self.b.META['builds'] = builds

    def tick(self, status, **up):
        s = dict(status=status, requested=time.time(), updated=time.time(), detail='健康检查超时', origin=ORIGIN, **up)
        if status == 'rolled_back': s['recovered'] = True
        self.b.save(self.b.UPGRADE_FILE, s)
        n = len(self.e.sent); self.b.upgrade_tick()
        return replies(self.e, n)

    def rows(self, status):
        self.current('1.0.0')
        yield '老记录有 from', self.tick(status, **{'from': '1.0.0', 'to': '1.0.1', 'commit': 'abc123'}), '1.0.1'
        self.current('6.0.0', builds=18, commit='5555555aaaa')
        yield '老记录没有 from', self.tick(status, **{'to': '6.0.0', 'commit': NEW[:10], 'old': OLD_MAIN, 'new': NEW}), NEW[:7]
        yield '新字段没有 from', self.tick(status, **{'to': '6.0.0', 'to_builds': 25, 'to_commit': NEW, 'old': OLD_MAIN, 'new': NEW}), NEW[:7]

    def test_failed_receipt_says_target_version(self):
        for name, text, target in self.rows('failed'):
            with self.subTest(name=name): self.assertIn(target, text, text)

    def test_rollback_receipt_says_target_version(self):
        for name, text, target in self.rows('rolled_back'):
            with self.subTest(name=name): self.assertIn(target, text, text)


if __name__ == '__main__':
    unittest.main()
