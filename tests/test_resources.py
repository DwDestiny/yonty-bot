"""resources.parse_mem：任务书“资源”一行的单位和边界（#47）。

Input:  app/ 下被测模块（按文件路径加载）；全是假数据，不连任何服务
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import importlib.util, os, sys, tempfile, unittest
from pathlib import Path
import json
import time
from bases import InstBase, V2Base  # noqa: E402

APP = Path(__file__).resolve().parent.parent / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


R = load('resources')
GB = 1024 ** 3


class ParseMemTest(unittest.TestCase):
    def test_gb(self): self.assertEqual(R.parse_mem('8G'), (8 * GB, ''))
    def test_mb(self): self.assertEqual(R.parse_mem('512M'), (512 * 1024 ** 2, ''))
    def test_fraction(self): self.assertEqual(R.parse_mem('1.5G'), (int(1.5 * GB), ''))
    def test_lowercase_unit(self): self.assertEqual(R.parse_mem('2g'), (2 * GB, ''))
    def test_kb_and_tb(self):
        self.assertEqual(R.parse_mem('4096K'), (4096 * 1024, ''))
        self.assertEqual(R.parse_mem('1T'), (1024 * GB, ''))
    def test_no_unit_means_gb(self): self.assertEqual(R.parse_mem('8'), (8 * GB, ''))
    def test_zero_and_empty(self):
        self.assertEqual(R.parse_mem('0'), (0, ''))
        self.assertEqual(R.parse_mem('0G（随便写）'), (0, ''))
        self.assertEqual(R.parse_mem(''), (0, ''))
        self.assertEqual(R.parse_mem(None), (0, ''))
    def test_no_number(self): self.assertEqual(R.parse_mem('不知道'), (0, ''))
    def test_fullwidth_basis(self):
        self.assertEqual(R.parse_mem('内存 8G（同仓库编译历史峰值 7.6G）'), (8 * GB, '同仓库编译历史峰值 7.6G'))
    def test_halfwidth_basis(self):
        self.assertEqual(R.parse_mem('内存 8G (同仓库编译历史峰值 7.6G)'), (8 * GB, '同仓库编译历史峰值 7.6G'))
    def test_mixed_brackets(self): self.assertEqual(R.parse_mem('2G（依据A)'), (2 * GB, '依据A'))
    def test_basis_stripped(self): self.assertEqual(R.parse_mem('2G（  依据  ）'), (2 * GB, '依据'))
    def test_unclosed_bracket_has_no_basis(self): self.assertEqual(R.parse_mem('3G（没闭合'), (3 * GB, ''))
    def test_basis_truncated_to_120(self):
        mem, why = R.parse_mem('2G（' + '甲' * 200 + '）')
        self.assertEqual((mem, why), (2 * GB, '甲' * 120))
    def test_first_number_wins(self): self.assertEqual(R.parse_mem('先 4G 再 16G'), (4 * GB, ''))


class FreezeFixTest(InstBase):
    """第 4 项：冻一个先等信号；可用内存停在两条线中间也能解冻或按中断交回。"""

    def run3(self):
        now = time.time()
        return [self.task(title=f'f{i}', status='running', unit=f'demo-task-f{i}', launched=now - 600 + i) for i in range(3)], now

    def test_no_cascade_within_settle_window(self):
        ts, now = self.run3()
        self.e.meminfo(8, 0.5)
        for dt in (0, 15, 30):
            self.t.freeze_tick(now=now + dt)
        self.assertEqual(len([x for x in ts if self.t.load(x['id']).get('frozen')]), 1, '15 秒内只冻一个')
        self.t.freeze_tick(now=now + 120)
        self.assertEqual(len([x for x in ts if self.t.load(x['id']).get('frozen')]), 2, '等够了、没缓过来才冻下一个')

    def test_thaw_with_hysteresis_and_stop_after_max(self):
        ts, now = self.run3()
        self.e.meminfo(8, 0.5); self.t.freeze_tick(now=now)
        f = [x for x in ts if self.t.load(x['id']).get('frozen')][0]
        self.e.meminfo(8, 1.3); self.t.freeze_tick(now=now + 120)
        self.assertFalse(self.t.load(f['id']).get('frozen'), '回到冻结线以上 0.5G 就解冻，不等底线')
        self.e.meminfo(8, 0.5); self.t.freeze_tick(now=now + 200)
        f = [x for x in ts if self.t.load(x['id']).get('frozen')][0]
        self.e.meminfo(8, 0.79)
        out = self.t.freeze_tick(now=now + 3600)
        x = self.t.load(f['id'])
        self.assertEqual(x['status'], 'lost'); self.assertFalse(x.get('frozen'))
        self.assertEqual(out[0][0], '停掉')
        self.assertTrue([e for e in self.t.events(f['id']) if e['kind'] == 'lost' and '冻了' in e['text']])


# ================= 4. 内存紧时冻结、缓过来解冻（方案 5.4）=================
class FreezeTest(V2Base):
    def run_task(self, title, launched, **kw):
        return self.task(title=title, status='running', unit=f'demo-task-{title}', launched=launched, **kw)

    def systemctl(self):
        p = self.e.logs['systemctl']
        return [json.loads(l)['argv'] for l in p.read_text().splitlines()] if p.exists() else []

    def test_freeze_lowest_priority_then_thaw(self):
        now = time.time()
        old = self.run_task('old', now - 600)
        new = self.run_task('new', now - 60)
        self.e.meminfo(8, 0.5)
        self.e.b.freeze_tick()
        self.assertIn(['--user', 'freeze', 'demo-task-new'], self.systemctl(), '先冻最晚开的')
        self.assertTrue(self.e.t.load(new['id']).get('frozen'))
        self.assertFalse(self.e.t.load(old['id']).get('frozen'))
        d = [x for x in self.e.decisions() if x['kind'] == '冻结']
        self.assertEqual(len(d), 1); self.assertIn('低于冻结线', d[0]['why'])
        self.assertTrue([c for a, b, c in self.e.sent if a == 'lark' and '冻结了' in c], '要告诉主人')
        # 冻着的时候不开新单元
        q = self.task(title='queued', status='approved')
        self.assertEqual(self.e.t.admit([self.e.t.load(q['id'])]), [])
        self.assertIn('冻着', self.e.t.load(q['id']).get('wait_why', '') + json.dumps(self.e.decisions(), ensure_ascii=False))
        # 刚冻上不解冻；缓过来、冻满一分钟后解冻
        self.e.meminfo(8, 6)
        self.e.b.freeze_tick()
        self.assertNotIn(['--user', 'thaw', 'demo-task-new'], self.systemctl())
        self.e.t.update(new['id'], frozen=now - 120)
        self.e.b.freeze_tick()
        self.assertIn(['--user', 'thaw', 'demo-task-new'], self.systemctl())
        t = self.e.t.load(new['id'])
        self.assertFalse(t.get('frozen')); self.assertTrue(t.get('thawed'))
        d = [x for x in self.e.decisions() if x['kind'] == '解冻']
        self.assertEqual(len(d), 1); self.assertIn('回到解冻线', d[0]['why'])

    def test_schedule_run_frozen_first_and_frozen_not_stuck(self):
        now = time.time()
        self.run_task('person', now - 30)
        sched = self.run_task('sched', now - 3000, schedule='proj#S1')
        self.e.meminfo(8, 0.5)
        self.e.b.freeze_tick()
        self.assertIn(['--user', 'freeze', 'demo-task-sched'], self.systemctl(), '定时运行先让路')
        self.e.b.STUCK_S = 60
        self.e.t.update(sched['id'], last_tool_at=now - 3000)
        self.e.b.task_tick()
        self.assertEqual(self.e.t.load(sched['id'])['status'], 'running', '冻着的不算卡住')
        self.assertIn('冻着', self.e.b.heartbeat_text(self.e.t.load(sched['id'])))


class UnitSlotTest(V2Base):
    """等主人批的活不占名额：单元总数只数在跑的本机任务。等批（pending）和因为等批挂起的（排队、等答复时带 hold）没有单元，不数；
    批了变回排队，照常受上限管。"""

    def test_pending_and_held_take_no_unit_slot(self):
        self.e.meminfo(64, 60)
        self.e.t.T['resources'] = dict(self.e.t.T.get('resources') or {}, max_units=1)
        why = {'why': '等主人定权限请求 p1（读权限），超时已自动拒绝', 'who': '服务'}
        self.task(title='挂着排队', status='approved', hold=why)
        self.task(title='挂着等答复', status='waiting', hold=why)
        waits = [self.task(title='等批' + str(i), status='pending', owner=False) for i in range(3)]
        q = self.task(title='排队', status='approved')
        got = self.e.t.admit([self.e.t.load(q['id'])])
        self.assertEqual([x['id'] for x in got], [q['id']], '等批、挂着的都没有单元，不占名额')
        self.assertEqual(self.e.t.load(q['id']).get('wait_why') or '', '')
        # 在跑的才占：上限 1，批了的变回排队，照常等名额
        run = self.task(title='在跑', status='running')
        self.e.t.update(waits[0]['id'], status='approved')
        p = self.e.t.load(waits[0]['id'])
        self.assertEqual(self.e.t.admit([p]), [], '批了照常排队')
        self.assertEqual(self.e.t.load(p['id'])['wait_why'], '等名额')
        self.e.t.update(run['id'], status='done')
        self.assertEqual([x['id'] for x in self.e.t.admit([self.e.t.load(p['id'])])], [p['id']])


if __name__ == '__main__': unittest.main()
