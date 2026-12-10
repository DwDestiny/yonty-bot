"""资源 R1（bot 空闲不空转）验收：只按任务书约定写，不看实现、不改 app/。

Input:  test_accept_flow.Inst 的临时实例（假 IM、假 agy）；合成 2000/4000 件已结束的活、10 件在跑的活、约 300KB 的模型清单
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网，不连 IM，不运行真的 claude、devin、zcode、agy

约定口径：一轮是 task_loop 的一拍，再带上飞书任务同步节拍 b.ftask_tick()（它在假 IM 下通常没事可办）；测试不等真实 5 秒，照现有测试的办法直接打拍。
读盘字节用包装 builtins.open / os.read 计数；第一轮允许建立缓存，第 2 轮起进入稳态。
"""
import builtins
import io
import json
import os
import stat
import statistics
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
from bases import OWNER  # noqa: E402

DONE_TASK_BYTES = 8192
DONE_EVENTS_BYTES = 4096
CATALOG_BYTES = 300 * 1024
ROUND_BUDGET = 200 * 1024
ROUNDS = 20
SCALED_ROUNDS = 3


def fake_im(cfg):
    """实例开假 IM；真渠道仍由夹具的假 CLI 挡住，不连任何真服务。"""
    cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}


def fast_systemctl(e):
    """本验收量的是服务自己读文件；把假 systemctl 换成 shell，避免 10 个在跑单元的进程查询拖慢打拍。"""
    f = e.bin / 'systemctl'
    f.write_text("#!/bin/sh\necho '{}'\n", encoding='utf-8')
    f.chmod(0o755)


def fitted_task_json(task, target):
    """把 task.json 的 brief 填充到目标字节数附近；内容是 ASCII，长度可按字节算。"""
    task = dict(task)
    task['brief'] = ''
    base = len((json.dumps(task, ensure_ascii=False, indent=1) + '\n').encode('utf-8'))
    task['brief'] = '任务书。\n' + 'x' * max(0, target - base - len('任务书。\n'.encode('utf-8')))
    return json.dumps(task, ensure_ascii=False, indent=1) + '\n'


def fitted_events(target):
    """约 4KB 的 events.jsonl：三条普通事件，用进展正文补齐。"""
    rows = [
        {'kind': 'start', 'text': '开工', 'ts': 1.0},
        {'kind': 'progress', 'text': '', 'ts': 2.0},
        {'kind': 'done', 'text': '完成了', 'ts': 3.0},
    ]

    def render():
        return ''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n' for r in rows)

    rows[1]['text'] = 'x' * max(0, target - len(render().encode('utf-8')))
    return render()


def write_done_tasks(inst, count, start_id, template):
    """在 state/tasks/<内部号>/ 下合成已结束的活：task.json 约 8KB、events.jsonl 约 4KB。"""
    root = Path(inst.inst) / 'state' / 'tasks'
    events = fitted_events(DONE_EVENTS_BYTES)
    now = time.time()
    for tid in range(start_id, start_id + count):
        d = root / str(tid)
        d.mkdir(parents=True, exist_ok=True)
        task = dict(template)
        task.update(
            title=f'已结束{tid}', status='done', id=tid, num=tid,
            created=now - 90000, updated=now - 86400, finished=now - 86400,
            posted=3, turn=1, session_id=f'sess-{tid}', branch=f'bot/proj-{tid}-1210',
            worktree=str(Path(inst.base) / 'tasks' / 'fcb-demo' / str(tid)),
            tree={'root': tid, 'parent': None, 'depth': 0},
        )
        (d / 'task.json').write_text(fitted_task_json(task, DONE_TASK_BYTES), encoding='utf-8')
        (d / 'events.jsonl').write_text(events, encoding='utf-8')


def write_catalog(path, model):
    """写一份形状正常、约 300KB 的模型清单；checked 是新的，取模型不该再跑外部 CLI。"""
    rows = []
    for i in range(1000):
        rows.append({'id': f'model-{i}', 'name': f'Model {i}', 'free': False, 'paid': False, 'detail': 'd' * 30})
    rows[0]['id'] = rows[0]['name'] = model
    data = {
        'agents': {'agy': {
            'checked': time.time(), 'supported': True, 'program': '/fake/agy', 'ok': True, 'login': None,
            'models': rows, 'dropped': 0, 'truncated': False, 'efforts': ['low', 'medium', 'high'], 'error': '',
        }},
        'defaults': {'agy': {'model': model, 'effort': '', 'ts': time.time()}},
    }
    text = json.dumps(data, ensure_ascii=False, indent=1)
    missing = CATALOG_BYTES - len(text.encode('utf-8'))
    if missing > 0:
        rows[-1]['detail'] += 'x' * missing
        text = json.dumps(data, ensure_ascii=False, indent=1)
    path.write_text(text, encoding='utf-8')


class CountingFile:
    """open() 返回值的薄代理：只给读出来的内容计字节，其余方法和属性原样转交。"""

    def __init__(self, fp, meter, name):
        self._fp, self._meter, self._name = fp, meter, name

    def _count(self, data):
        if isinstance(data, bytes):
            self._meter.add(len(data), self._name)
        elif isinstance(data, str):
            self._meter.add(len(data) if data.isascii() else len(data.encode('utf-8')), self._name)
        elif isinstance(data, list):
            for x in data: self._count(x)
        return data

    def read(self, *args, **kw): return self._count(self._fp.read(*args, **kw))
    def readline(self, *args, **kw): return self._count(self._fp.readline(*args, **kw))
    def readlines(self, *args, **kw): return self._count(self._fp.readlines(*args, **kw))

    def readinto(self, buf):
        n = self._fp.readinto(buf)
        if n: self._meter.add(n, self._name)
        return n

    def __iter__(self): return self
    def __next__(self): return self._count(next(self._fp))
    def __enter__(self): self._fp.__enter__(); return self
    def __exit__(self, *args): return self._fp.__exit__(*args)
    def __getattr__(self, name): return getattr(self._fp, name)


class ReadMeter:
    """包装 builtins.open / os.read 的读字节计数器。os.read 只数普通文件，不把进程管道当读盘。"""

    def __init__(self):
        self.bytes = 0
        self.files = 0
        self.by_file = {}

    def add(self, n, name=''):
        self.bytes += n
        if name: self.by_file[name] = self.by_file.get(name, 0) + n

    def open(self, file, *args, **kw):
        fp = self._real_open(file, *args, **kw)
        mode = str(args[0] if args else kw.get('mode', 'r'))
        if not any(x in mode for x in 'r+'): return fp
        try:
            regular = stat.S_ISREG(os.fstat(fp.fileno()).st_mode)
        except (AttributeError, OSError):
            regular = False
        if not regular: return fp
        self.files += 1
        return CountingFile(fp, self, os.fspath(file))

    def os_read(self, fd, n, *args):
        data = self._real_os_read(fd, n, *args)
        try:
            regular = stat.S_ISREG(os.fstat(fd).st_mode)
        except OSError:
            regular = False
        if regular: self.add(len(data))
        return data

    def __enter__(self):
        self._real_open, self._real_io_open = builtins.open, io.open
        self._real_os_read = os.read
        builtins.open = io.open = self.open
        os.read = self.os_read
        return self

    def __exit__(self, *args):
        builtins.open, io.open = self._real_open, self._real_io_open
        os.read = self._real_os_read
        return False

    def top(self, n=5):
        return sorted(self.by_file.items(), key=lambda x: -x[1])[:n]


class ResR1Base(TB.ProductThreadsCase):
    def make_instance(self):
        e = A.Inst(self, cfg_patch=fake_im, lead=False)
        fast_systemctl(e)
        A.vendor_fakes(e, ('agy',))
        return e

    def round(self, e):
        """后台循环的一轮：task_loop 一拍里的各个节拍，加飞书任务节拍。测试不等真实 5 秒，照现有测试的办法直接打拍。"""
        now = time.time()
        e.b.task_tick()
        e.b.quota_tick(now)
        for name in ('v2_tick', 'freeze_tick', 'scope_tick', 'delivery_tick', 'outbox_tick', 'schedules_tick',
                     'stall_tick', 'retro_tick', 'upgrade_tick', 'perm_tick'):
            getattr(e.b, name)()
        e.b.ftask_tick()

    def measured_round(self, e):
        with ReadMeter() as m:
            self.round(e)
        return m



class IdleReadBudgetTest(ResR1Base):
    """2000 件已结束的活这份重夹具只建一次：预算和规模两条断言共用同一个实例。"""

    @classmethod
    def setUpClass(cls):
        cls._case = unittest.TestCase()
        e = A.Inst(cls._case, cfg_patch=fake_im, lead=False)
        fast_systemctl(e)
        A.vendor_fakes(e, ('agy',))
        now = time.time()
        cls.running = [e.task(status='running', title=f'在跑{i}', launched=now - 60, turn=1) for i in range(10)]
        first = cls.running[0]['id']
        cls.template = json.loads((Path(e.inst) / 'state' / 'tasks' / str(first) / 'task.json').read_text(encoding='utf-8'))
        start = max(x['id'] for x in cls.running) + 1
        write_done_tasks(e, 2000, start, cls.template)
        write_catalog(Path(e.inst) / 'state' / 'agents-models.json', 'r1-model-a')
        cls.e, cls.next_id, cls.baseline, cls.meters = e, start + 2000, None, None

    @classmethod
    def tearDownClass(cls):
        cls._case.doCleanups()

    def run20(self):
        meters, values = [], []
        for _ in range(ROUNDS):
            m = self.measured_round(self.e)
            meters.append(m); values.append(m.bytes)
        type(self).baseline, type(self).meters = values, meters
        return values, meters

    def test_01_idle_rounds_stay_within_byte_budget(self):
        """约定第 1 条前半：20 轮里第 2 轮起，每轮打开读取的字节数合计 ≤200KB。"""
        values, meters = self.run20()
        over = [(i + 1, n) for i, n in enumerate(values) if i and n > ROUND_BUDGET]
        detail = '; '.join(f'第{i}轮{n / 1024:.1f}KB' for i, n in over[:5])
        rounds = [round(n / 1024, 1) for n in values]
        self.assertFalse(over, f'第 2 轮起每轮读盘应 ≤200KB；超出：{detail}；20 轮 KB：{rounds}；第 2 轮热点：{meters[1].top()}')

    def test_02_done_task_growth_does_not_increase_steady_state_reads(self):
        """约定第 1 条后半：已结束的活 2000 → 4000，稳态每轮读盘字节不增长（允许 10% 抖动）。"""
        if self.baseline is None: self.run20()
        write_done_tasks(self.e, 2000, self.next_id, self.template)
        self.round(self.e)   # 新加的 2000 件允许第一次入缓存；比较的是之后的稳态
        scaled = [self.measured_round(self.e).bytes for _ in range(SCALED_ROUNDS)]
        base = statistics.median(self.baseline[1:])
        limit = base * 1.10
        too_much = [n for n in scaled if n > limit]
        self.assertFalse(too_much, '已结束的活 2000→4000 后稳态读盘不应增长；'
                         f'2000 件中位 {base / 1024:.1f}KB，4000 件各轮 {[round(n / 1024, 1) for n in scaled]}KB，上限 {limit / 1024:.1f}KB')


class FreshnessTest(ResR1Base):
    def test_task_update_is_visible_on_the_next_rounds_board(self):
        """约定第 2 条前半：经 tasks.update 改一件在跑的活，下一轮看板看到新状态。"""
        e = self.make_instance()
        task = e.task(status='running', title='R1-看板探测', launched=time.time(), turn=1)
        before = e.b.team.board(e.t)
        self.assertIn('进行中 R1-看板探测', before)
        e.t.update(task['id'], status='waiting')
        self.round(e)
        after = e.b.team.board(e.t)
        self.assertIn('等回复 R1-看板探测', after)
        self.assertNotIn('进行中 R1-看板探测', after)

    def test_model_catalog_file_change_is_visible_on_next_read(self):
        """约定第 2 条后半：改 state/agents-models.json，下一次取模型拿到新内容，不吃旧缓存。"""
        e = self.make_instance()
        path = Path(e.inst) / 'state' / 'agents-models.json'
        write_catalog(path, 'r1-model-a')
        first = e.t.agents.profile(e.t._me(), 'agy')
        self.assertEqual(first['model'], 'r1-model-a')
        write_catalog(path, 'r1-model-b')
        second = e.t.agents.profile(e.t._me(), 'agy')
        self.assertEqual(second['model'], 'r1-model-b')
        self.assertIn('r1-model-b', [m['id'] for m in second['models']])
        self.assertNotIn('r1-model-a', [m['id'] for m in second['models']])

    def test_mutating_a_loaded_task_dict_does_not_poison_the_next_load(self):
        """约定第 3 条：调用方原地改 tasks.load 返回的字典字段，不影响下一次 tasks.load。"""
        e = self.make_instance()
        task = e.task(status='running', title='R1-缓存隔离', launched=time.time(), turn=1)
        loaded = e.t.load(task['id'])
        loaded['status'] = 'corrupted'
        loaded['title'] = '被调用方改坏'
        again = e.t.load(task['id'])
        self.assertEqual(again['status'], 'running')
        self.assertEqual(again['title'], 'R1-缓存隔离')


if __name__ == '__main__':
    unittest.main()
