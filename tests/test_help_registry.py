"""斜杠命令唯一登记表和 /help 逐字对照。

Input:  app/bridge_commands.py 的命令登记表；tests/fixtures/help_snapshots.json（登记表演进前录下的中英输出）
Output: unittest 结果
Pos:    registry 任务的行为不变钉：/help 中英首屏、分组、全部、同事和群里视图逐字同快照。
"""
import importlib.util
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_i18n_e2e as E  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPSHOTS = json.load(open(os.path.join(ROOT, 'tests', 'fixtures', 'help_snapshots.json'), encoding='utf-8'))
GROUPS = ('assign', 'progress', 'members', 'automation', 'perms', 'agents', 'system')


def load_repo_module(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SlashRegistryShapeTest(unittest.TestCase):
    def test_every_command_row_has_the_registry_fields(self):
        sreg = load_repo_module('test_slash_registry_shape', 'app/slash_registry.py')
        required = {'slash', 'group', 'feature', 'handler', 'owner', 'private', 'tasks', 'ambient', 'decide', 'help'}
        for cid, row in sreg.COMMAND_REGISTRY.items():
            with self.subTest(cid=cid):
                self.assertFalse(required - set(row), '缺字段：' + ', '.join(sorted(required - set(row))))
                self.assertIn(row['group'], sreg.HELP_ORDER)
                self.assertTrue(row['feature'].endswith('.md'))
                self.assertTrue(os.path.exists(os.path.join(ROOT, '.agents', 'skills', 'verify-yonty-bot', 'features', row['feature'])), row['feature'])
                if row['help']:
                    self.assertIn('usage', row); self.assertIn('desc', row)

    def test_help_tables_are_derived_not_a_second_registry(self):
        sreg = load_repo_module('test_slash_registry_derive', 'app/slash_registry.py')
        commands, groups = sreg.help_tables()
        self.assertEqual({c for c, r in sreg.COMMAND_REGISTRY.items() if r['help']}, set(commands))
        self.assertEqual({c for c, r in sreg.COMMAND_REGISTRY.items() if r['help']}, {c for xs in groups.values() for c in xs})


class HelpSnapshotMixin:
    CLS = None
    LANGKEY = ''

    def help_rows(self, c):
        ev = c.e.ev('/help')
        rows = {'owner_private_main': c.b.help_text(ev, True),
                'owner_private_all': c.b.help_text(ev, True, 'all')}
        for g in GROUPS: rows['owner_private_group_' + g] = c.b.help_text(ev, True, g)
        rows['mate_private_main'] = c.b.help_text(c.e.ev('/help', sender='ou_mate'), False)
        rows['owner_group_main'] = c.b.help_text(dict(ev, chat_type='group'), True)
        return rows

    def test_help_output_matches_recorded_snapshot_exactly(self):
        c = self.CLS('test_help_screen_and_groups_have_no_chinese')
        c.setUp()
        try: rows = self.help_rows(c)
        finally: c.tearDown()
        self.assertEqual(SNAPSHOTS[self.LANGKEY], rows)


class ZhHelpSnapshotTest(HelpSnapshotMixin, unittest.TestCase):
    CLS = E.ZhHelpTest
    LANGKEY = 'zh'


class EnHelpSnapshotTest(HelpSnapshotMixin, unittest.TestCase):
    CLS = E.HelpTest
    LANGKEY = 'en'


if __name__ == '__main__':
    unittest.main()
