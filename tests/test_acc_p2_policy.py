"""P2 策略进配置（MR-A1 + MR-A2）盲验收：只按 contract.frozen.md §4、§5 的约定写，不看实现。

Input:  test_accept_flow.Inst 的临时实例（假 Claude、假 IM）；仓库里的 app/config.example.json 和 docs/config.md
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网，不跑真的智能体

约定没给死的参数形状，本文件取这些自然写法：
1. tasks.pick_model 按现有公开入口调用：pick_model(role, verify, ex, model="", effort="", forced=False, craft="")；
   返回 dict，至少含 model、effort、auto_model；能不能继续自动升档看 auto_up 是否为 True。
2. tasks.next_tier 的输入是带 model、effort 的任务 dict；返回下一档 dict，到顶返回 None。
3. tasks.escalate 的输入是任务内部 id、升档原因、最近验证输出、最近总结；升档后的预算读任务记录里的 budget。
4. agents.agents_order 传入完整配置形状 {"tasks": {...}}；只断言返回内容的顺序，不断言 tuple/list 类型。
5. tasks.model_policy 的子键可以局部写：没写的子键沿用缺省。配置错误里的“含键名”按包含层级里的关键单词认定，
   例如 model_policy 和 tiers，不绑死点分隔写法。
"""
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
DEFAULT_ORDER = ['claude', 'agy', 'devin', 'pi', 'zcode']


def public_agents():
    """直接按文件加载 app/agents.py：agents_order 是纯配置入口，不需要实例。"""
    spec = importlib.util.spec_from_file_location('acc_p2_agents', APP / 'agents.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def doc_row(field):
    """docs/config.md 字段表里的那一行。"""
    text = (ROOT / 'docs' / 'config.md').read_text(encoding='utf-8')
    for line in text.splitlines():
        if line.startswith('| `' + field + '`'):
            return line
    return ''


def two_tier_patch(cfg):
    cfg.setdefault('tasks', {})['model_policy'] = {
        'tiers': [
            {'model': 'sonnet', 'effort': 'low'},
            {'model': 'sonnet', 'effort': 'high'},
        ]
    }


def dev_only_auto_roles_patch(cfg):
    cfg.setdefault('tasks', {})['model_policy'] = {'auto_roles': ['开发']}


def cloud_policy_patch(cfg):
    cfg.setdefault('tasks', {})['model_policy'] = {
        'tiers': [{'model': 'sonnet', 'effort': 'low'}],
        'auto_roles': ['', '开发'],
    }


def xhigh_factor1_patch(cfg):
    cfg.setdefault('tasks', {})['model_policy'] = {
        'escalation_budget': {'model': 'opus', 'xhigh_factor': 1}
    }


def bad_startup_patch(cfg):
    cfg.setdefault('tasks', {})['model_policy'] = {'tiers': []}
    cfg.setdefault('tasks', {})['auto_assign'] = {'candidates': [{'agent': 'no-such-agent'}]}


class InstCase(unittest.TestCase):
    def make_inst(self, cfg_patch=None):
        return A.Inst(self, cfg_patch=cfg_patch, lead=False)

    def assert_tier(self, got, model, effort):
        self.assertIsNotNone(got)
        self.assertEqual((got.get('model'), got.get('effort')), (model, effort))

    def assert_key_lines(self, lines, *parts):
        hit = [x for x in lines if all(p in x for p in parts)]
        self.assertTrue(hit, f'配置错误里应有包含 {parts} 的一行；实际：{lines}')


class SampleConfigTest(InstCase):
    def test_a1_agents_order_is_in_example_and_empty_config_returns_default_order(self):
        sample = json.loads((APP / 'config.example.json').read_text(encoding='utf-8'))
        with self.subTest(part='example config'):
            self.assertEqual(sample.get('tasks', {}).get('agents_order'), DEFAULT_ORDER)

        with self.subTest(part='empty config'):
            agents = public_agents()
            self.assertEqual(list(agents.agents_order({'tasks': {}})), DEFAULT_ORDER)

    def test_a1_resources_and_team_examples_match_documented_defaults(self):
        sample = json.loads((APP / 'config.example.json').read_text(encoding='utf-8'))
        with self.subTest(part='resources example'):
            resources = sample.get('tasks', {}).get('resources', {})
            self.assertEqual(resources.get('default_small_gb'), 2)

        with self.subTest(part='team example'):
            team = sample.get('team', {})
            got = {k: team.get(k) for k in ('max_parallel', 'max_tasks', 'max_reviews', 'brief_check')}
            self.assertEqual(got, {'max_parallel': 4, 'max_tasks': 8, 'max_reviews': 2, 'brief_check': True})

        with self.subTest(part='documented defaults'):
            resource_doc = doc_row('tasks.resources.default_small_gb')
            team_doc = doc_row('team')
            self.assertIn('`2`', resource_doc)
            for text in ('`max_parallel` 4', '`max_tasks` 8', '`max_reviews` 2', '`brief_check` true'):
                self.assertIn(text, team_doc)


class DefaultPolicyTest(InstCase):
    def test_a1_without_policy_pick_model_keeps_legacy_rules(self):
        e = self.make_inst()
        pm = e.t.pick_model

        for role in ('', '开发'):
            got = pm(role, 'npm test', '')
            self.assertEqual((got['model'], got['effort'], got['auto_model']), ('sonnet', 'medium', True), role)
        got = pm('开发', 'npm test', '', 'opus', 'xhigh')
        self.assertEqual((got['model'], got['effort'], got['auto_model']), ('sonnet', 'medium', True))

        got = pm('开发', '', '', 'opus', 'medium')
        self.assertEqual((got['model'], got['effort'], got['auto_model']), ('sonnet', 'high', False))
        got = pm('评审', '', '', 'opus', 'medium')
        self.assertEqual((got['model'], got['effort']), ('opus', 'medium'))
        got = pm('评审', '', '', 'opus', 'high')
        self.assertEqual((got['model'], got['effort']), ('opus', 'medium'))
        for hard_effort in ('xhigh', 'max'):
            got = pm('产品', '', '', 'sonnet', hard_effort)
            self.assertEqual((got['model'], got['effort']), ('sonnet', 'high'))
        got = pm('产品', '', '', 'sonnet', 'xhigh', True)
        self.assertEqual((got['model'], got['effort']), ('sonnet', 'xhigh'))

    def test_a2_default_local_verified_task_starts_at_first_tier_and_climbs_chain(self):
        e = self.make_inst()
        got = e.t.pick_model('', 'npm test', '')
        self.assertEqual((got['model'], got['effort'], got['auto_model']), ('sonnet', 'medium', True))

        self.assert_tier(e.t.next_tier({'model': 'haiku', 'effort': 'low'}), 'sonnet', 'medium')
        first = e.t.next_tier({'model': 'sonnet', 'effort': 'medium'})
        self.assert_tier(first, 'opus', 'medium')
        second = e.t.next_tier({'model': 'opus', 'effort': 'medium'})
        self.assert_tier(second, 'opus', 'xhigh')
        self.assertIsNone(e.t.next_tier({'model': 'opus', 'effort': 'xhigh'}))
        self.assertIsNone(e.t.next_tier({'model': 'opus', 'effort': 'max'}))

    def test_a2_default_opus_start_review_and_craft_rules(self):
        e = self.make_inst()
        pm = e.t.pick_model

        got = pm('开发', '', '', 'opus', 'medium')
        self.assertEqual((got['model'], got['effort']), ('sonnet', 'high'))
        got = pm('评审', '', '', 'opus', 'medium')
        self.assertEqual((got['model'], got['effort']), ('opus', 'medium'))

        craft = pm('开发', 'npm test', '', craft='首屏动效')
        self.assertEqual((craft['model'], craft['effort'], craft['auto_model']), ('opus', 'medium', True))
        for hard_effort in ('xhigh', 'max'):
            hard = pm('开发', 'npm test', '', 'sonnet', hard_effort, craft='首屏动效')
            self.assertEqual((hard['model'], hard['effort']), ('opus', hard_effort))

    def test_a2_cloud_task_does_not_auto_pick_or_escalate(self):
        e = self.make_inst(cloud_policy_patch)
        got = e.t.pick_model('开发', 'npm test', 'cloud')
        self.assertIs(got.get('auto_model'), False)
        self.assertIsNot(got.get('auto_up'), True)


class CustomPolicyTest(InstCase):
    def test_a2_custom_two_tiers_are_the_whole_chain(self):
        e = self.make_inst(two_tier_patch)
        got = e.t.pick_model('开发', 'npm test', '')
        self.assertEqual((got['model'], got['effort'], got['auto_model']), ('sonnet', 'low', True))

        up = e.t.next_tier({'model': 'sonnet', 'effort': 'low'})
        self.assert_tier(up, 'sonnet', 'high')
        self.assertIsNone(e.t.next_tier({'model': 'sonnet', 'effort': 'high'}))
        for tier in (got, up):
            self.assertNotEqual(tier.get('model'), 'opus')

    def test_a2_custom_auto_roles_control_which_roles_are_auto_picked(self):
        e = self.make_inst(dev_only_auto_roles_patch)
        pm = e.t.pick_model

        no_role = pm('', 'npm test', '')
        self.assertIs(no_role.get('auto_model'), False)
        self.assertEqual((no_role['model'], no_role['effort']), ('', ''))

        written = pm('', 'npm test', '', 'sonnet', 'low')
        self.assertEqual((written['model'], written['effort'], written['auto_model']), ('sonnet', 'low', False))

        dev = pm('开发', 'npm test', '')
        self.assertEqual((dev['model'], dev['effort'], dev['auto_model']), ('sonnet', 'medium', True))

    def escalated_task(self, e, model, effort):
        """cost 取 0、原预算取很小：预算差异只反映升档估算的倍数，不混入已花费用和原预算下限。"""
        task = e.task(status='running', role='开发', verify='true', model=model, effort=effort,
                      cost=0, budget=0.1, budget_why='测试')
        e.t.escalate(task['id'], '验证两次没过', '验证输出末尾', '上一次总结')
        return e.t.load(task['id'])

    def test_a2_xhigh_escalation_budget_uses_configured_factor(self):
        default = self.make_inst()
        default_xhigh = self.escalated_task(default, 'opus', 'medium')
        default_opus = self.escalated_task(default, 'sonnet', 'medium')
        self.assertEqual((default_xhigh['model'], default_xhigh['effort']), ('opus', 'xhigh'))
        self.assertGreater(default_opus['budget'], 0)
        self.assertAlmostEqual(default_xhigh['budget'] / default_opus['budget'], 2.0)

        custom = self.make_inst(xhigh_factor1_patch)
        custom_xhigh = self.escalated_task(custom, 'opus', 'medium')
        custom_opus = self.escalated_task(custom, 'sonnet', 'medium')
        self.assertEqual((custom_xhigh['model'], custom_xhigh['effort']), ('opus', 'xhigh'))
        self.assertAlmostEqual(custom_xhigh['budget'], custom_opus['budget'])


class BadConfigTest(InstCase):
    def write_config(self, e, data):
        p = e.inst / 'config.json'
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    def test_a1_bad_policy_at_startup_is_reported_and_defaults_are_used(self):
        e = self.make_inst(bad_startup_patch)
        lines = e.b.config_problem_lines()
        self.assert_key_lines(lines, 'model_policy')
        self.assert_key_lines(lines, 'auto_assign')

        got = e.t.pick_model('', 'npm test', '')
        self.assertEqual((got['model'], got['effort'], got['auto_model']), ('sonnet', 'medium', True))
        self.assert_tier(e.t.next_tier({'model': 'sonnet', 'effort': 'medium'}), 'opus', 'medium')

    def test_a1_bad_policy_shapes_are_reported_with_config_keys(self):
        e = self.make_inst()
        p = e.inst / 'config.json'
        original = p.read_text(encoding='utf-8')

        def mp(value):
            return lambda data: data.setdefault('tasks', {}).__setitem__('model_policy', value)

        def aa(value):
            return lambda data: data.setdefault('tasks', {}).__setitem__('auto_assign', value)

        valid_tier = {'model': 'sonnet', 'effort': 'medium'}
        cases = [
            ('empty tiers', mp({'tiers': []}), ('model_policy', 'tiers')),
            ('five tiers', mp({'tiers': [valid_tier] * 5}), ('model_policy', 'tiers')),
            ('tier model outside tasks.models', mp({'tiers': [{'model': 'not-in-models', 'effort': 'medium'}]}), ('model_policy', 'tiers')),
            ('bad tier effort', mp({'tiers': [{'model': 'sonnet', 'effort': 'ultra'}]}), ('model_policy', 'tiers')),
            ('model_policy wrong type', mp('bad'), ('model_policy',)),
            ('unknown auto-assign candidate', aa({'candidates': [{'agent': 'no-such-agent'}]}), ('auto_assign', 'candidates')),
            ('candidates wrong type', aa({'candidates': 'zcode'}), ('auto_assign', 'candidates')),
            ('bad front regex', aa({'front_pattern': '['}), ('auto_assign', 'front_pattern')),
            ('bad risk regex', aa({'risk_pattern': '['}), ('auto_assign', 'risk_pattern')),
        ]
        try:
            for name, mutate, parts in cases:
                with self.subTest(name=name):
                    data = json.loads(original)
                    mutate(data)
                    self.write_config(e, data)
                    self.assert_key_lines(e.b.config_problem_lines(), *parts)
        finally:
            p.write_text(original, encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
