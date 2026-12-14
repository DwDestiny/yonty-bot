"""P1b MR1 的中立能力词表、harness 工具映射和旧工具名兼容翻译。

Input:  app/permcaps.py（按文件路径加载）；纯数据和纯函数，不连任何服务
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；逐条覆盖 contract.frozen.md §4 MR1 的七条行为句子
"""
import importlib.util
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


P = load('permcaps')

CAPS_V1 = [
    'fs.read.file',
    'fs.read.notebook',
    'fs.search.content',
    'fs.search.path',
    'fs.search.list',
    'fs.write.file',
    'fs.edit.file',
    'fs.edit.file_multi',
    'fs.edit.notebook',
    'shell.exec',
    'web.fetch',
    'web.search',
    'agent.spawn',
    'mcp.use',
]


class CapsCatalogTest(unittest.TestCase):
    def test_caps_v1_exact_and_atomic(self):
        self.assertEqual(list(P.CAPS_V1), CAPS_V1)
        self.assertEqual(len(P.CAPS_V1), 14)
        self.assertEqual(len(set(P.CAPS_V1)), len(P.CAPS_V1))
        self.assertTrue(all(isinstance(cap, str) and cap for cap in P.CAPS_V1))
        for group in P.CAP_INPUT_ALIASES:
            self.assertNotIn(group, P.CAPS_V1)

    def test_star_expands_to_frozen_catalog(self):
        got = P.expand_caps('*', 'v1')
        self.assertEqual(got, CAPS_V1)
        for cap in ('web.fetch', 'web.search', 'agent.spawn', 'mcp.use'):
            self.assertIn(cap, got)
        with self.assertRaises(ValueError):
            P.expand_caps('*', 'v0')

    def test_expand_caps_keeps_explicit_order_and_rejects_non_atoms(self):
        got = P.expand_caps(['shell.exec', 'fs.read.file', 'shell.exec'], 'v1')
        self.assertEqual(got, ['shell.exec', 'fs.read.file'])
        for bad in ('fs.read', 'fs.unknown', '', None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    P.expand_caps([bad], 'v1')

    def test_input_aliases_expand_only_for_new_input(self):
        self.assertEqual(P.expand_input_caps(['fs.read'], 'v1'), ['fs.read.file', 'fs.read.notebook'])
        self.assertEqual(P.expand_input_caps(['fs.search'], 'v1'), ['fs.search.content', 'fs.search.path', 'fs.search.list'])
        self.assertEqual(P.expand_input_caps(['fs.edit'], 'v1'), ['fs.edit.file', 'fs.edit.file_multi', 'fs.edit.notebook'])
        with self.assertRaises(ValueError):
            P.expand_input_caps(['mcp'], 'v1')


EXPECTED_MAP = {
    'claude': {
        'fs.read.file': ('Read',),
        'fs.read.notebook': ('NotebookRead',),
        'fs.search.content': ('Grep',),
        'fs.search.path': ('Glob',),
        'fs.search.list': ('LS',),
        'fs.write.file': ('Write',),
        'fs.edit.file': ('Edit',),
        'fs.edit.file_multi': ('MultiEdit',),
        'fs.edit.notebook': ('NotebookEdit',),
        'shell.exec': ('Bash',),
        'web.fetch': ('WebFetch',),
        'web.search': ('WebSearch',),
        'agent.spawn': ('Task',),
        'internal.plan': ('TodoWrite', 'ToolSearch'),
    },
    'agy': {
        'fs.read.file': ('read_file', 'view_file'),
        'fs.read.notebook': None,
        'fs.search.content': ('grep_search',),
        'fs.search.path': ('find_by_name',),
        'fs.search.list': ('list_dir',),
        'fs.write.file': ('write_file', 'write_to_file'),
        'fs.edit.file': ('edit_file', 'replace_file_content'),
        'fs.edit.file_multi': ('multi_replace_file_content',),
        'fs.edit.notebook': ('notebook_edit',),
        'shell.exec': ('run_command',),
        'web.fetch': ('read_url_content',),
        'web.search': ('search_web',),
        'agent.spawn': ('invoke_subagent',),
        'internal.plan': ('update_steps', 'command_status'),
    },
    'devin': {
        'fs.read.file': ('read',),
        'fs.read.notebook': ('notebook_read',),
        'fs.search.content': ('grep',),
        'fs.search.path': ('find_file_by_name',),
        'fs.search.list': None,
        'fs.write.file': ('write',),
        'fs.edit.file': ('edit',),
        'fs.edit.file_multi': None,
        'fs.edit.notebook': ('notebook_edit',),
        'shell.exec': ('exec',),
        'web.fetch': ('webfetch',),
        'web.search': ('web_search',),
        'agent.spawn': ('run_subagent',),
        'internal.plan': ('todo_write',),
    },
    'pi': {
        'fs.read.file': ('read',),
        'fs.read.notebook': None,
        'fs.search.content': None,
        'fs.search.path': None,
        'fs.search.list': None,
        'fs.write.file': ('write',),
        'fs.edit.file': ('edit',),
        'fs.edit.notebook': None,
        'shell.exec': ('bash',),
        'web.fetch': None,
        'web.search': None,
        'agent.spawn': None,
        'internal.plan': None,
    },
    # ZCode 行由 MR2 真机探针落定（证据 Z1 有事件的、Z2 运行时包注册的）：读/写/编辑/shell/web 是 Claude 名，
    # 搜索先按 Grep/Glob（运行时包里注册着，探针会话没暴露），没有 notebook、列目录和多处编辑工具
    'zcode': {
        'fs.read.file': ('Read',),
        'fs.read.notebook': None,
        'fs.search.content': ('Grep',),
        'fs.search.path': ('Glob',),
        'fs.search.list': None,
        'fs.write.file': ('Write',),
        'fs.edit.file': ('Edit',),
        'fs.edit.file_multi': None,
        'fs.edit.notebook': None,
        'shell.exec': ('Bash',),
        'web.fetch': ('WebFetch',),
        'web.search': ('WebSearch',),
        'agent.spawn': None,
        'internal.plan': ('TodoWrite',),
    },
}


class HarnessMapTest(unittest.TestCase):
    def test_map_covers_five_harnesses_and_matches_contract(self):
        self.assertEqual(tuple(P.HARNESS_MAP), P.HARNESS_NAMES)
        self.assertEqual(P.HARNESS_MAP, EXPECTED_MAP)
        self.assertEqual(P.SCOPE_EXPAND_TOOLS, {'devin': ('request_scope',)})

    def test_internal_plan_exact(self):
        self.assertEqual(list(P.INTERNAL_PLAN_TOOLS), ['TodoWrite', 'ToolSearch', 'update_steps', 'command_status', 'todo_write'])
        for harness, names in (
                ('claude', ('TodoWrite', 'ToolSearch')),
                ('agy', ('update_steps', 'command_status')),
                ('devin', ('todo_write',)),
                ('zcode', ('TodoWrite',))):
            with self.subTest(harness=harness):
                self.assertEqual(P.HARNESS_MAP[harness]['internal.plan'], names)
        self.assertIsNone(P.HARNESS_MAP['pi']['internal.plan'])

    def test_every_native_tool_maps_to_one_capability(self):
        for harness, row in P.HARNESS_MAP.items():
            seen = {}
            for cap, names in row.items():
                if names is None: continue
                self.assertIsInstance(names, tuple)
                self.assertTrue(names)
                self.assertEqual(len(set(names)), len(names))
                for name in names:
                    self.assertIsInstance(name, str)
                    self.assertTrue(name)
                    self.assertNotIn(name, seen, f'{harness}/{name} 归了两个能力')
                    seen[name] = cap
            self.assertEqual(P.reverse_map(harness), seen)

    def test_capability_of_and_mapping_state(self):
        self.assertEqual(P.capability_of('agy', 'read_file'), 'fs.read.file')
        self.assertEqual(P.capability_of('agy', 'view_file'), 'fs.read.file')
        self.assertEqual(P.capability_of('agy', 'multi_replace_file_content'), 'fs.edit.file_multi')
        self.assertEqual(P.capability_of('devin', 'find_file_by_name'), 'fs.search.path')
        self.assertEqual(P.capability_of('devin', 'todo_write'), 'internal.plan')
        self.assertEqual(P.capability_of('pi', 'bash'), 'shell.exec')
        self.assertEqual(P.capability_of('zcode', 'Read'), 'fs.read.file')
        self.assertEqual(P.capability_of('agy', 'read_file2'), '')
        self.assertEqual(P.capability_of('devin', 'request_scope'), 'scope.expand')
        with self.assertRaises(ValueError):
            P.capability_of('unknown-harness', 'read')
        self.assertEqual(P.mapping_state('claude', 'web.fetch'), 'tools')
        self.assertEqual(P.mapping_state('pi', 'web.fetch'), 'none')
        self.assertEqual(P.mapping_state('agy', 'web.fetch'), 'tools')
        self.assertEqual(P.mapping_state('zcode', 'internal.plan'), 'tools')
        self.assertEqual(P.mapping_state('zcode', 'fs.search.content'), 'tools')
        # ZCode 没有 notebook、列目录、多处编辑的原生工具：这几格是 none，原生名归一成空串（调用方按未知拒绝）
        self.assertEqual(P.mapping_state('zcode', 'fs.read.notebook'), 'none')
        self.assertEqual(P.mapping_state('zcode', 'fs.search.list'), 'none')
        self.assertEqual(P.capability_of('zcode', 'NotebookRead'), '')
        self.assertEqual(P.capability_of('zcode', 'Grep'), 'fs.search.content')
        self.assertEqual(P.capability_of('zcode', 'Glob'), 'fs.search.path')
        self.assertEqual(P.capability_of('zcode', 'TodoWrite'), 'internal.plan')
        self.assertEqual(P.capability_of('zcode', 'WebFetch'), 'web.fetch')

    def test_zcode_row_is_pinned_to_probe_evidence(self):
        """ZCode 的每一格都有探针证据编号，编号指得到夹具里登记过的那次探针或运行时包的查看。"""
        self.assertEqual(sorted(P.HARNESS_MAP_EVIDENCE), ['agy', 'devin', 'zcode'])
        cells = [c for c in P.CAPS_V1 if c != 'mcp.use'] + [P.INTERNAL_PLAN]
        zcode = P.HARNESS_MAP['zcode']
        self.assertEqual(sorted(zcode), sorted(cells))
        self.assertEqual(sorted(P.HARNESS_MAP_EVIDENCE['zcode']), sorted(cells))
        # Z1 是跑过小任务的探针，Z2 是运行时包的注册表；搜索两格和 None 的格子看 Z2，其余看 Z1
        self.assertEqual({c for c, e in P.HARNESS_MAP_EVIDENCE['zcode'].items() if e == 'Z2'},
                         {'fs.read.notebook', 'fs.search.content', 'fs.search.path', 'fs.search.list',
                          'fs.edit.file_multi', 'fs.edit.notebook'})


class LegacyTranslationTest(unittest.TestCase):
    def test_readonly_translation_exact(self):
        got = P.translate_legacy_tools(['Read', 'Grep', 'Glob'])
        self.assertEqual(got, ['fs.read.file', 'fs.search.content', 'fs.search.path'])
        self.assertNotIn('fs.search.list', got)
        self.assertNotIn('fs.read.notebook', got)

    def test_execute_translation_exact(self):
        got = P.translate_legacy_tools(['Read', 'Grep', 'Glob', 'Edit', 'Write', 'Bash'])
        self.assertEqual(got, ['fs.read.file', 'fs.search.content', 'fs.search.path', 'fs.edit.file', 'fs.write.file', 'shell.exec'])
        for cap in ('fs.edit.file_multi', 'fs.edit.notebook', 'fs.search.list', 'fs.read.notebook'):
            self.assertNotIn(cap, got)

    def test_fine_grained_legacy_names_translate_only_when_explicit(self):
        pairs = {
            'LS': 'fs.search.list',
            'NotebookRead': 'fs.read.notebook',
            'MultiEdit': 'fs.edit.file_multi',
            'NotebookEdit': 'fs.edit.notebook',
        }
        for tool, cap in pairs.items():
            with self.subTest(tool=tool):
                self.assertEqual(P.legacy_tool_cap(tool), cap)
                self.assertEqual(P.translate_legacy_tools([tool]), [cap])
        self.assertEqual(P.translate_legacy_tools(['Read']), ['fs.read.file'])

    def test_other_legacy_names_and_order_translate_exactly(self):
        tools = ['WebFetch', 'WebSearch', 'Task', 'Write', 'Edit', 'Bash']
        self.assertEqual(P.translate_legacy_tools(tools), ['web.fetch', 'web.search', 'agent.spawn', 'fs.write.file', 'fs.edit.file', 'shell.exec'])
        self.assertEqual(P.translate_legacy_tools(['Read', 'Read', 'Grep']), ['fs.read.file', 'fs.search.content'])

    def test_legacy_tool_normalization_case_aliases_and_qualifiers(self):
        """成员权限写法的统一入口：大小写不敏感；各家 shell 别名归一成 Bash；Tool(spec) 的限定部分原样留住。"""
        cases = {
            'read': 'Read', 'BASH': 'Bash', 'bash': 'Bash', 'shell': 'Bash', 'run_command': 'Bash',
            'execute_command': 'Bash', 'exec': 'Bash', 'Bash(git:*)': 'Bash(git:*)', 'bash(git status:*)': 'Bash(git status:*)',
            'run_command(git status:*)': 'Bash(git status:*)',
        }
        for raw, canon in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(P.normalize_legacy_tool(raw), canon)
        self.assertEqual(P.split_legacy_tools('Read Bash(git status:*) Write'), ['Read', 'Bash(git status:*)', 'Write'])
        got = P.normalize_legacy_tools(['read', 'bash', 'Bash(git status:*)', 'run_command', 'Read2'])
        self.assertEqual(got['tools'], ['Read', 'Bash', 'Bash(git status:*)', 'Read2'])
        self.assertEqual(got['unknown'], ['Read2'])
        self.assertIn('shell.exec', P.translate_legacy_tools(['Bash(git status:*)']))
        detail = P.translate_legacy_tools_detail(['todowrite', 'read'])
        self.assertEqual((detail['internal'], detail['caps'], detail['unknown']), ([], [], ['todowrite', 'read']))

    def test_internal_and_unknown_names_never_become_caps(self):
        detail = P.translate_legacy_tools_detail(['TodoWrite', 'ToolSearch', 'Read2', 'fs.read'])
        self.assertEqual(detail['caps'], [])
        self.assertEqual(detail['internal'], ['TodoWrite', 'ToolSearch'])
        self.assertEqual(detail['unknown'], ['Read2', 'fs.read'])
        self.assertEqual(P.legacy_tool_cap('TodoWrite'), '')
        self.assertEqual(P.legacy_tool_cap('Read2'), '')
        self.assertEqual(P.translate_legacy_tools(['Read2']), [])
        self.assertEqual(P.legacy_caps(['Read', 'Read2']), ['fs.read.file'])
        with self.assertRaisesRegex(ValueError, 'Read2'):
            P.translate_legacy_tools(['Read', 'Read2'], strict=True)

    def test_legacy_invalid_specs_translate_to_no_capability(self):
        """secfix D：非 shell 的 Tool(spec)、空限定 Bash() 都按认不出；手写 scope 里 caps 已冻结时也不能靠它放行。"""
        self.assertEqual(P.legacy_caps(['Read(/safe/*)']), [])
        self.assertEqual(P.legacy_caps(['Bash()']), [])
        self.assertIn('fs.read.file', P.legacy_caps(['Read(/safe/*)', 'Read']))
        self.assertIn('shell.exec', P.legacy_caps(['Bash()', 'Bash']))
        self.assertEqual(P.invalid_legacy_tool_specs(['Read(/safe/*)', 'Bash()', 'Bash(git:*)']), ['Read(/safe/*)', 'Bash()'])
        self.assertEqual(P.legacy_spec_blocked_caps(['Read(/safe/*)', 'Bash()']), {'fs.read.file', 'shell.exec'})
        self.assertEqual(P.legacy_spec_blocked_caps(['Read(/safe/*)', 'Read']), set())
        err, _tools = P.validate_scope_tools(['Bash()'])
        self.assertTrue(err.startswith('empty-shell-spec:'), err)
        err, _tools = P.validate_scope_tools(['Bash(*)'])
        self.assertTrue(err.startswith('wildcard-shell-spec:'), err)
        err, _tools = P.validate_scope_tools(['Bash(GIT:*)'])
        self.assertTrue(err.startswith('case-shell-spec:'), err)
        self.assertEqual(P.validate_scope_tools(['Bash(git:*)'])[0], '')
        # secfix4-5：名字和冒号之间有空格等畸形写法。钩子按空白切词再比前缀，Bash(git :*) 和 Bash(git:*) 一个意思，却像是多了一层限制
        for bad in ('Bash(git :*)', 'Bash(git\t:*)', 'Bash(git  status:*)', 'Bash(ls :*)', 'Bash(gi:t:*)', 'Bash(git: *)', 'Bash(git:*:*)'):
            with self.subTest(tool=bad):
                err, _tools = P.validate_scope_tools([bad])
                self.assertTrue(err, bad + " 要当场拒")
                self.assertIn(err.split(":", 1)[0], ("malformed-shell-spec", "wildcard-shell-spec"), err)
        self.assertEqual(P.validate_scope_tools(['Bash(git:*)', 'Bash(git status:*)', 'Read'])[0], '')


class ShellQualifierTest(unittest.TestCase):
    """带限定的 shell（fixqual）：范围-工具名单对 shell 的真实意思；五家“shell 限定能执行”的能力表。"""

    def test_scope_tools_say_whether_shell_is_whole_or_qualified(self):
        """名单里有不带限定的 Bash 就是整个 shell；只有 Bash(限定) 时限定逐条列出，重复的留一个。
        只认精确的 Claude 形状：别名、别的工具的限定都不算 shell 的限定。"""
        self.assertEqual(P.shell_scope_rules(['Read', 'Write', 'Bash']), {'whole': True, 'qualified': []})
        self.assertEqual(P.shell_scope_rules(['Read', 'Write', 'Bash(git:*)']), {'whole': False, 'qualified': ['git:*']})
        self.assertEqual(P.shell_scope_rules(['Bash(git status:*)', 'Bash(git status:*)']), {'whole': False, 'qualified': ['git status:*']})
        self.assertEqual(P.shell_scope_rules(['Bash', 'Bash(git:*)']), {'whole': True, 'qualified': ['git:*']})
        self.assertEqual(P.shell_scope_rules(None), {'whole': False, 'qualified': []})
        for tool, spec in (('Bash(git:*)', 'git:*'), ('Bash', ''), ('Read(x)', ''), ('run_command(git:*)', ''), ('Bash(  )', '')):
            with self.subTest(tool=tool): self.assertEqual(P.shell_qualifier_spec(tool), spec)

    def test_qualified_shell_is_still_shell_in_the_capability_translation(self):
        """限定不改变能力翻译：Bash(git:*) 还是 shell.exec；限定本身留在对照的 tools 里，钩子按它逐段核。"""
        self.assertIn('shell.exec', P.translate_legacy_tools(['Bash(git:*)']))

    def test_every_family_states_whether_it_executes_a_qualified_shell(self):
        """能力表里“shell 限定能执行”一项五家都有定论：claude 原生认这条规则；agy（两种传输）、ZCode、Devin、Pi 自己不认，
        靠钩子按命令前缀拦，限定都能执行到。没声明的家按不能执行。"""
        A = load('agents')
        self.assertIn('shell_qualifier', A.CAP_KEYS)
        for name in P.HARNESS_NAMES:
            with self.subTest(agent=name):
                cls = A.AGENTS[name]
                self.assertTrue(A.caps_of(cls)['shell_qualifier'], name)
                self.assertTrue(A.caps_of(cls, {'transport': 'acp'})['shell_qualifier'], name)
        self.assertFalse(A.caps_of(type('Bare', (), {'caps': {}}), {})['shell_qualifier'])

    def test_every_family_states_whether_controller_text_can_stream(self):
        """能力表里“主控文字能流式”一项五家都有定论：能当主控的四家（claude、agy、devin、pi）适配层都能把增量文字翻给主控聊天；
        zcode 的适配器不支持主控对话轮，照实标不能流式（主幕僚 12-14 裁定）；没声明的家按不能流式。"""
        A = load('agents')
        self.assertIn('text_stream', A.CAP_KEYS)
        for name in P.HARNESS_NAMES:
            with self.subTest(agent=name):
                cls = A.AGENTS[name]
                want = name != 'zcode'
                self.assertEqual(want, bool(A.caps_of(cls)['text_stream']), name)
                self.assertEqual(want, bool(A.caps_of(cls, {'transport': 'acp'})['text_stream']), name)
        self.assertFalse(A.caps_of(type('Bare', (), {'caps': {}}), {})['text_stream'])


if __name__ == '__main__':
    unittest.main()
