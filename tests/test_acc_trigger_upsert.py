"""触发器和 webhook 盯事的稳定键（--key）：重复提交不建第二份，改了内容原地更新，编号和已跑次数保留。

Input:  test_member_team.Base（临时实例，项目 proj 有主负责人“负责人”）、test_ops_cmds.Harness；命令走真的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只通过对外命令（trigger、hook 的参数和回执 JSON）驱动，内容全是虚构的
"""
import json, os, sys, unittest, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_member_team as MT  # noqa: E402
import test_ops_cmds as OC  # noqa: E402

LEAD = MT.LEAD


def uniq(p='k'): return f'{p}-{uuid.uuid4().hex[:8]}'


class TriggerKey(MT.Base):
    def add(self, key=None, when='每 30 分钟', text='看一眼数据', member=LEAD, extra=(), name=None):
        args = ['trigger', '--do', 'add', '--member', member, '--when', when, '--session', '新开', '--name', name or (f'n-{key}' if key else uniq('n')), *extra]
        if key is not None: args += ['--key', key]
        return self.go(*args, text=text)

    def mine(self, member=LEAD):
        """这个成员名下还没停的定时触发器（直接读调度表，只数条数）。"""
        return [s for s in self.t._mod('scheduler').all_() if s.get('member') == member and s.get('status') not in ('stopped', 'done')]

    def listing(self): return json.dumps(self.go('trigger', '--do', 'list'), ensure_ascii=False)

    # ---- 约定 1：第一次出现照常新建 ----
    def test_first_use_creates_with_ref(self):
        k = uniq(); n = len(self.mine())
        r = self.add(k)
        self.assertTrue(r['ok'], r); self.assertTrue(r.get('ref'), r); self.assertEqual(r.get('changed'), 'created', r)
        self.assertEqual(len(self.mine()), n + 1)

    # ---- 约定 2：同成员同键同内容，不新建 ----
    def test_same_content_is_noop(self):
        k = uniq(); r1 = self.add(k); n = len(self.mine())
        self.assertEqual(r1.get('changed'), 'created', r1)
        r2 = self.add(k)
        self.assertTrue(r2['ok'], r2); self.assertEqual(r2.get('ref'), r1.get('ref')); self.assertEqual(r2.get('changed'), 'none', r2)
        self.assertEqual(len(self.mine()), n, '没有建第二份')

    # ---- 约定 3：内容不同，原地整份更新，编号和已跑次数不变 ----
    def test_changed_content_updates_in_place_keeping_ref_and_runs(self):
        k = uniq(); r1 = self.add(k, text='旧的任务书-' + k)
        self.assertEqual(r1.get('changed'), 'created', r1)
        sch = self.t._mod('scheduler'); sc = sch.by_ref(r1['ref'])
        sch.patch(self.t, sc['id'], runs=3)
        n = len(self.mine())
        r2 = self.add(k, when='每 45 分钟', text='新的任务书-' + k)
        self.assertTrue(r2['ok'], r2); self.assertEqual(r2.get('ref'), r1['ref']); self.assertEqual(r2.get('changed'), 'updated', r2)
        self.assertEqual(len(self.mine()), n, '原地更新，不多不少')
        sc2 = sch.by_ref(r1['ref'])
        self.assertEqual(sc2.get('runs'), 3, '已跑次数保留')
        dump = json.dumps(sc2, ensure_ascii=False)
        self.assertIn('新的任务书-' + k, dump); self.assertNotIn('旧的任务书-' + k, dump)
        self.assertIn('45', dump, '下次按新的时间表')
        r3 = self.add(k, when='每 45 分钟', text='新的任务书-' + k)
        self.assertEqual(r3.get('changed'), 'none', '更新后再交同样的内容就是没变化')

    def test_only_to_or_session_change_also_updates(self):
        """整份更新：只改会话方式也算内容不同。"""
        k = uniq(); r1 = self.add(k)
        r2 = self.go('trigger', '--do', 'add', '--member', LEAD, '--when', '每 30 分钟', '--session', '接着', '--key', k, text='看一眼数据')
        self.assertTrue(r2['ok'], r2); self.assertEqual((r2.get('ref'), r2.get('changed')), (r1.get('ref'), 'updated'), r2)

    # ---- 约定 4：键相同成员不同，互不相干 ----
    def test_same_key_different_member_independent(self):
        self.sub('小乙')
        k = uniq()
        r1 = self.add(k, member=LEAD); r2 = self.add(k, member='小乙')
        self.assertEqual((r1.get('changed'), r2.get('changed')), ('created', 'created'), (r1, r2))
        self.assertTrue(r1.get('ref') and r2.get('ref')); self.assertNotEqual(r1['ref'], r2['ref'])
        r3 = self.add(k, member='小乙', text='小乙的新任务书')
        self.assertEqual((r3.get('ref'), r3.get('changed')), (r2['ref'], 'updated'), r3)
        self.assertEqual(self.add(k, member=LEAD).get('changed'), 'none', '改小乙的不影响负责人的那条')

    def test_different_keys_same_member_are_separate(self):
        a, b = uniq('a'), uniq('b')
        ra, rb = self.add(a), self.add(b)
        self.assertEqual((ra.get('changed'), rb.get('changed')), ('created', 'created'))
        self.assertNotEqual(ra.get('ref'), rb.get('ref'))

    # ---- 约定 5：停掉后同键再 add，重新启用 ----
    def stopped_one(self, k, text='停之前-'):
        r1 = self.add(k, text=text + k)
        self.assertEqual(r1.get('changed'), 'created', r1)
        st = self.go('trigger', '--do', 'stop', '--ref', r1['ref']); self.assertTrue(st['ok'], st)
        self.assertEqual(self.t._mod('scheduler').by_ref(r1['ref'])['status'], 'stopped')
        return r1

    def line_of(self, ref):
        return [l for l in self.listing().replace('\\n', '\n').split('\n') if ref in l]

    # ---- 新约定：按键提交只改内容，不改启停状态 ----
    def test_stopped_then_add_different_updates_but_stays_stopped(self):
        k = uniq(); r1 = self.stopped_one(k)
        r2 = self.add(k, text='停之后-' + k)
        self.assertTrue(r2['ok'], r2); self.assertEqual((r2.get('ref'), r2.get('changed')), (r1['ref'], 'updated'), r2)
        self.assertEqual(r2.get('status'), 'stopped', r2)
        sc = self.t._mod('scheduler').by_ref(r1['ref'])
        self.assertEqual(sc['status'], 'stopped'); self.assertIn('停之后-' + k, json.dumps(sc, ensure_ascii=False))
        self.assertTrue(any('停' in l or 'stopped' in l for l in self.line_of(r1['ref'])), self.listing())
        self.assertFalse([x for x in self.mine() if x.get('ref') == r1['ref']], '停着的不算在跑')

    def test_stopped_then_add_same_is_none_and_stays_stopped(self):
        k = uniq(); r1 = self.stopped_one(k)
        r2 = self.add(k, text='停之前-' + k)
        self.assertTrue(r2['ok'], r2); self.assertEqual((r2.get('ref'), r2.get('changed')), (r1['ref'], 'none'), r2)
        self.assertEqual(r2.get('status'), 'stopped', r2)
        self.assertEqual(self.t._mod('scheduler').by_ref(r1['ref'])['status'], 'stopped')

    def test_active_receipt_carries_status(self):
        r = self.add(uniq()); self.assertEqual(r.get('status'), 'active', r)

    def test_trigger_list_hides_next_for_paused_proposed_and_stopped(self):
        """trigger --do list 用同一处运行安排判断：暂停、待批、停用都不写下次时间；暂停给主控能执行的恢复命令。"""
        k = uniq(); r = self.add(k)
        sch = self.t._mod('scheduler'); sc = sch.by_ref(r['ref'])
        for reason, verb in (('', 'resume'), ('probe_sig', 'approve')):
            sch.patch(self.t, sc['id'], status='paused', pause_reason=reason)
            line = self.line_of(r['ref'])[0]
            self.assertNotIn('下次', line)
            self.assertIn('恢复后按原时间继续', line)
            self.assertIn(f'tasks.py sched --do {verb} --ref ' + r['ref'], line)
        sch.patch(self.t, sc['id'], status='proposed')
        line = self.line_of(r['ref'])[0]
        self.assertNotIn('下次', line)
        self.assertIn('批准后才会运行', line); self.assertIn('tasks.py sched --do approve --ref ' + r['ref'], line)
        sch.patch(self.t, sc['id'], status='stopped')
        line = self.line_of(r['ref'])[0]
        self.assertNotIn('下次', line); self.assertIn('不会再运行', line)

    def test_stop_twice_is_idempotent(self):
        k = uniq(); r1 = self.stopped_one(k)
        st = self.go('trigger', '--do', 'stop', '--ref', r1['ref'])
        self.assertTrue(st['ok'], st)
        self.assertEqual(self.t._mod('scheduler').by_ref(r1['ref'])['status'], 'stopped')

    # ---- 约定 6：不带 --key 行为不变（main 上也应该绿） ----
    def test_without_key_behaves_as_before(self):
        n = len(self.mine())
        r1 = self.add(); r2 = self.add()
        for r in (r1, r2): self.assertTrue(r['ok'], r)
        self.assertEqual(len(self.mine()), n + 2)
        self.assertNotIn(r1.get('changed'), ('none', 'updated'))

    # ---- 约定 7：list 显示键 ----
    def test_list_shows_key(self):
        k = uniq('lk'); self.add(k)
        self.assertIn(k, self.listing())

    # ---- 约定 8：键不合规 ----
    def test_bad_keys_rejected(self):
        self.assertEqual(self.add(uniq()).get('changed'), 'created', '对照：合规的键能建')
        n = len(self.mine())
        for bad in ('有 空格', 'a/b', 'a b', '中文键', 'x' * 65, 'a;b', 'a\\b'):
            r = self.add(bad)
            self.assertFalse(r['ok'], (bad, r)); self.assertNotIn(r.get('changed'), ('created', 'updated', 'none'))
            self.assertTrue(r.get('error') or r.get('msg'), '要说明合规写法')
        self.assertEqual(len(self.mine()), n, '不合规的一条都没建')

    def test_good_keys_accepted(self):
        for good in ('a', 'x' * 64, f'pack.v1_{uuid.uuid4().hex[:6]}-daily:am', uniq('K')):
            r = self.add(good)
            self.assertTrue(r['ok'], (good, r)); self.assertEqual(r.get('changed'), 'created', (good, r))

    # ---- 约定 9：权限不变 ----
    def test_other_member_cannot_touch_via_key(self):
        """没有管理权的成员不能借 --key 改别人的触发器（也不能借同键读到它的存在）。"""
        self.sub('小乙')
        k = uniq(); r1 = self.add(k, text='负责人的原文-' + k)
        self.assertEqual(r1.get('changed'), 'created', r1)
        self.run_as('小乙')
        r2 = self.add(k, member=LEAD, text='小乙想改-' + k)
        self.assertFalse(r2['ok'], r2); self.assertNotEqual(r2.get('changed'), 'updated')
        dump = json.dumps(self.t._mod('scheduler').by_ref(r1['ref']), ensure_ascii=False)
        self.assertIn('负责人的原文-' + k, dump); self.assertNotIn('小乙想改-' + k, dump)
        r3 = self.add(k, member=LEAD, text='负责人的原文-' + k)
        self.assertFalse(r3['ok'], '相同内容也不能借它探路成“没变化”')

    def test_unknown_member_with_key_rejected(self):
        r = self.add(uniq(), member='根本没有这个人')
        self.assertFalse(r['ok'], r)

    def test_member_key_does_not_cross_to_subordinate_scope_rules(self):
        """主负责人给下级带键挂触发器照旧可以；下级不能反过来给上级挂。"""
        self.sub('小乙'); k = uniq()
        r = self.add(k, member='小乙'); self.assertEqual(r.get('changed'), 'created', r)
        self.run_as('小乙')
        r2 = self.add(uniq(), member=LEAD); self.assertFalse(r2['ok'], r2)

    # ---- 外部事件触发器（trigger --source）也认键 ----
    def watch_add(self, key=None, match='@me', text='有人提到就回', member=LEAD):
        for c in (self.b.CFG, self.t.CFG): c['webhook'] = {'sources': {'gh': {'kind': 'hmac', 'secret': 's' * 32}}}
        args = ['trigger', '--do', 'add', '--member', member, '--source', 'gh', '--match', match, '--session', '接着']
        if key is not None: args += ['--key', key]
        return self.go(*args, text=text)

    def watches(self, member=LEAD):
        return [w for w in self.t._mod('webhook').watches(str(self.e.inst)) if w.get('member') == member and w.get('status') == 'active']

    def test_source_trigger_upsert(self):
        k = uniq(); n = len(self.watches())
        r1 = self.watch_add(k); self.assertTrue(r1['ok'], r1); self.assertEqual(r1.get('changed'), 'created', r1)
        r2 = self.watch_add(k)
        self.assertEqual((r2.get('ref'), r2.get('changed')), (r1.get('ref'), 'none'), r2)
        self.assertEqual(len(self.watches()), n + 1)
        r3 = self.watch_add(k, match='@you', text='新的说明-' + k)
        self.assertEqual((r3.get('ref'), r3.get('changed')), (r1.get('ref'), 'updated'), r3)
        self.assertEqual(len(self.watches()), n + 1)
        w = [x for x in self.watches() if x.get('ref') == r1['ref']][0]
        dump = json.dumps(w, ensure_ascii=False); self.assertIn('@you', dump); self.assertNotIn('@me', dump)
        self.assertIn(k, self.listing())

    def test_source_trigger_keeps_fired_count(self):
        k = uniq(); r1 = self.watch_add(k); self.assertEqual(r1.get('changed'), 'created', r1)
        w = [x for x in self.watches() if x.get('ref') == r1['ref']][0]
        self.b.watch_fire(w, 'gh', {'delivery': uniq('d')}, b'{"text": "hi @me"}')
        fired = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x['ref'] == r1['ref']][0].get('fired', 0)
        self.assertGreaterEqual(fired, 1)
        r2 = self.watch_add(k, match='@other'); self.assertEqual((r2.get('ref'), r2.get('changed')), (r1['ref'], 'updated'), r2)
        again = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x['ref'] == r1['ref']][0]
        self.assertEqual(again.get('fired', 0), fired, '已跑次数不变')

    def test_source_trigger_without_key_unchanged(self):
        n = len(self.watches())
        r1, r2 = self.watch_add(), self.watch_add()
        self.assertTrue(r1['ok'] and r2['ok'], (r1, r2))
        self.assertEqual(len(self.watches()), n + 2)

    def test_source_trigger_stopped_then_add_stays_stopped(self):
        k = uniq(); r1 = self.watch_add(k)
        self.assertEqual(r1.get('changed'), 'created', r1)
        self.assertTrue(self.go('trigger', '--do', 'stop', '--ref', r1['ref'])['ok'])
        self.assertFalse([w for w in self.watches() if w.get('ref') == r1['ref']])
        r2 = self.watch_add(k, match='@you')
        self.assertTrue(r2['ok'], r2); self.assertEqual((r2.get('ref'), r2.get('changed'), r2.get('status')), (r1['ref'], 'updated', 'stopped'), r2)
        self.assertFalse([w for w in self.watches() if w.get('ref') == r1['ref']], '仍是停的')
        r3 = self.watch_add(k, match='@you')
        self.assertEqual((r3.get('ref'), r3.get('changed'), r3.get('status')), (r1['ref'], 'none', 'stopped'), r3)
        self.assertFalse([w for w in self.watches() if w.get('ref') == r1['ref']])
        self.assertTrue(self.go('trigger', '--do', 'stop', '--ref', r1['ref'])['ok'], '重复停幂等')


class HookKey(OC.Harness):
    """hook（外部事件来源）不认 --key，这次不做：只守不带键的行为不变。"""
    def setUp(self):
        super().setUp()
        self.b.CFG['webhook'] = {'listen': '127.0.0.1:0'}
        self.b.WH_SRV = None; self.b.hook_reload()
        self.addCleanup(lambda: (self.b.WH_SRV.shutdown(), self.b.WH_SRV.server_close()) if self.b.WH_SRV else None)
        self.sf = self.e.work / 'hook.key'; self.sf.write_text('k' * 48 + '\n')

    def hook(self, *args):
        self.turns([('好', [(['hook', *args], '')]), ('[不回]', [])])
        self.say('配一下')
        return self.receipts()[-1]

    def add(self, name, key=None, why='回复提及', rate=None):
        a = ['--do', 'add', '--name', name, '--secret-file', str(self.sf), '--why', why]
        if rate: a += ['--rate', str(rate)]
        if key is not None: a += ['--key', key]
        return self.hook(*a)

    def reqs(self): return len(self.t._mod('perms').load(self.t._me())['reqs'])

    def test_without_key_unchanged(self):
        """hook --do add 不带键：行为不变。"""
        r1 = self.add(uniq('fwd')); r2 = self.add(uniq('fwd'))
        self.assertTrue(r1['ok'] and r2['ok'], (r1, r2))
        self.assertNotIn(r1.get('changed'), ('none', 'updated'))



if __name__ == '__main__':
    unittest.main()
