"""retro.cause_of 和 rounds：返工原因和返工轮数的边界（#50）。

Input:  app/ 下被测模块（按文件路径加载）；全是假数据，不连任何服务
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import importlib.util, os, sys, tempfile, unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


R = load('retro')


def ev(kind, ts): return {'kind': kind, 'ts': ts}
def ins(ts, n=1, text='', who='主人', kind='指令'): return {'ts': ts, 'n': n, 'text': text, 'who': who, 'kind': kind}


class CausesConfigTest(unittest.TestCase):
    """#69：返工原因的分类可配置；内置默认不变，“下一步”总在；配置写坏了用内置。"""
    def test_custom(self):
        c = R.causes_from({'retro': {'causes': {'CI机器': 'CI 机器出毛病', '额度': '额度用完'}}})
        self.assertEqual(list(c), ['CI机器', '额度', '下一步'])
    def test_default_and_bad(self):
        self.assertEqual(R.causes_from({}), R.DEFAULT_CAUSES)
        for bad in ({'a b': 'x'}, {'x': 1}, [], {}):
            self.assertEqual(R.causes_from({'retro': {'causes': bad}}), R.DEFAULT_CAUSES, bad)
    def test_instance_config_drives_retro_and_ops(self):
        import json, shutil
        with tempfile.TemporaryDirectory() as d:
            for n in ('retro.py', 'ops.py', 'i18n.py'): shutil.copy(APP / n, Path(d) / n)
            (Path(d) / 'config.json').write_text(json.dumps({'retro': {'causes': {'CI机器': 'CI 机器出毛病'}}}, ensure_ascii=False), encoding='utf-8')
            def ld(n):
                sp = importlib.util.spec_from_file_location('c_' + n, Path(d) / (n + '.py')); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
            r, o = ld('retro'), ld('ops')
            self.assertEqual(r.cause_of('t1', {'n': 1, 'text': '原因：CI机器'}, {}), 'CI机器')
            self.assertEqual(o.REASONS, ('CI机器', '下一步'))
            self.assertEqual(o.check('dispatch', {'title': '试', 'agent': 'demo'}), '')


class CauseOfTest(unittest.TestCase):
    def test_fullwidth_colon(self): self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '原因：做错\n改一下'}, {}), '做错')
    def test_halfwidth_colon(self): self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '原因: 做错'}, {}), '做错')
    def test_leading_spaces(self): self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '先说点别的\n   原因：任务书漏'}, {}), '任务书漏')
    def test_text_beats_label(self): self.assertEqual(R.cause_of('t1', {'n': 2, 'text': '原因：做错'}, {'t1:2': '环境'}), '做错')
    def test_unknown_cause_falls_back_to_label(self):
        self.assertEqual(R.cause_of('t1', {'n': 2, 'text': '原因：心情不好'}, {'t1:2': '环境'}), '环境')
    def test_no_line_falls_back_to_label(self): self.assertEqual(R.cause_of('t1', {'n': 3, 'text': '再改改'}, {'t1:3': '需求变'}), '需求变')
    def test_label_key_is_task_and_number(self): self.assertEqual(R.cause_of('t1', {'n': 3, 'text': ''}, {'t2:3': '环境', 't1:4': '环境'}), '')
    def test_nothing_returns_empty(self):
        self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '没有原因行'}, {}), '')
        self.assertEqual(R.cause_of('t1', {'n': 1}, {}), '')
        self.assertEqual(R.cause_of('t1', {'n': 1, 'text': None}, {}), '')
    def test_cause_mid_line_not_recognized(self): self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '这次的原因：做错'}, {}), '')

    def test_custom_reason_is_its_own_category_when_unlabeled(self):
        """成员写自定义返工原因（原因： 方向做错了）：没有模型标注时记成它自己一类，不算"还没标原因"（验收 tclose 第 5 条）。"""
        self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '原因： 方向做错了'}, {}), '方向做错了')
        self.assertEqual(R.cause_of('t1', {'n': 1, 'text': '原因：方向做错了\n接着改'}, {}), '方向做错了')
        self.assertNotEqual(R.cause_of('t1', {'n': 1, 'text': '原因：方向做错了'}, {}), '', '不能算没标')
        self.assertNotEqual(R.cause_of('t1', {'n': 1, 'text': '原因：方向做错了'}, {}), '没标', '不能算没标')


class RoundsTest(unittest.TestCase):
    def rs(self, status, evs, inbox): return R.rounds({'status': status}, evs, inbox)

    def test_instructions_between_dones_form_one_round(self):
        a, b = ins(15, 1), ins(16, 2)
        self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20)], [a, b]), [[a, b]])

    def test_segment_without_instruction_not_counted(self):
        a = ins(35, 1)
        self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20), ev('done', 30), ev('done', 40)], [a]), [[a]])

    def test_failed_also_splits(self):
        a, b = ins(15, 1), ins(25, 2)
        self.assertEqual(self.rs('done', [ev('done', 10), ev('failed', 20), ev('done', 30)], [a, b]), [[a], [b]])

    def test_service_not_counted(self): self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20)], [ins(15, who='服务')]), [])

    def test_non_instruction_kind_not_counted(self):
        self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20)], [ins(15, kind='提问'), ins(16, kind='回报')]), [])

    def test_missing_kind_counts_as_instruction(self):
        x = {'ts': 15, 'n': 1, 'who': '主人'}
        self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20)], [x]), [[x]])

    def test_before_first_done_not_counted(self): self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20)], [ins(5)]), [])

    def test_boundary_belongs_to_earlier_segment(self):
        a = ins(20, 1)
        self.assertEqual(self.rs('done', [ev('done', 10), ev('done', 20), ev('done', 30)], [a]), [[a]])
        self.assertEqual(self.rs('done', [ev('done', 20), ev('done', 30)], [ins(20)]), [])

    def test_open_status_counts_trailing_instruction(self):
        for st in ('approved', 'running', 'waiting'):
            a = ins(15, 1)
            self.assertEqual(self.rs(st, [ev('done', 10)], [a]), [[a]], st)

    def test_other_status_ignores_trailing_instruction(self):
        for st in ('done', 'failed', 'lost', 'queued'):
            self.assertEqual(self.rs(st, [ev('done', 10)], [ins(15)]), [], st)

    def test_no_done_no_rounds(self): self.assertEqual(self.rs('running', [ev('question', 10)], [ins(15)]), [])

    def test_other_event_kinds_do_not_split(self):
        a, b = ins(12, 1), ins(18, 2)
        self.assertEqual(self.rs('done', [ev('done', 10), ev('question', 15), ev('done', 20)], [a, b]), [[a, b]])


if __name__ == '__main__': unittest.main()
