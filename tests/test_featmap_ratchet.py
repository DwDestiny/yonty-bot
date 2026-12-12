"""功能地图对账棘轮：命令面从代码登记表现算，features/ 里缺一条就红。

Input:  app/ops.py 的 OPS（tasks.py 子命令和 --do 动词唯一来源）、app/bridge_commands.py 的 HELP_COMMANDS/help.usage.* 和
        service_command/task_command/v2_command 实现、app/present.py 的批准命令拼法、.agents/skills/verify-yonty-bot/features/
Output: unittest 结果
Pos:    静态棘轮。功能地图条目只看各文件“## 子功能”一节：命令写在代码块、_ctl_ 操作里都不算数；
        确属智能体内部协议、不由主人功能地图单独验的命令登记在 OPS_EXEMPT 并写清为什么，条数只许减。
"""
import ast
import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'features'


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ops_inventory():
    """tasks.py 子命令的 --do 动词表：OPS 是唯一来源，测试不抄一份。"""
    ops = load_module('featmap_ops', ROOT / 'app' / 'ops.py')
    rows = []
    for name, spec in ops.OPS.items():
        for verb in ops.choices(spec['args'].get('do', {})):
            rows.append((name, str(verb), f'tasks.py {name} --do {verb}'))
    return rows


def bridge_literal(name):
    tree = ast.parse((ROOT / 'app' / 'bridge_commands.py').read_text(encoding='utf-8'), 'app/bridge_commands.py')
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f'app/bridge_commands.py 里没有 {name} 登记表')


def default_listen_command():
    """旁听斜杠命令在实例里可配；地图登记代码里的默认写法，从 bridge 的默认配置字面值读。"""
    tree = ast.parse((ROOT / 'app' / 'bridge.py').read_text(encoding='utf-8'), 'app/bridge.py')
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'AMB' for t in node.targets)): continue
        call = node.value
        if isinstance(call, ast.Call) and call.args and isinstance(call.args[0], ast.Dict):
            for key, value in zip(call.args[0].keys, call.args[0].values):
                if isinstance(key, ast.Constant) and key.value == 'command' and isinstance(value, ast.Constant):
                    return str(value.value)
    raise AssertionError('app/bridge.py 里没有旁听命令的默认 slash 写法')


def help_slash_tokens():
    """help 命令登记表里真正能发出去的 slash 写法：占位符按 help_usage 的同一份来源解开，不手抄。"""
    i18n = load_module('featmap_i18n', ROOT / 'app' / 'i18n.py')
    present = load_module('featmap_present', ROOT / 'app' / 'present.py')
    out = set()
    for cid, spec in bridge_literal('HELP_COMMANDS').items():
        usage = i18n.TEXT[spec['usage']]['zh']
        if cid == 'listen': usage = usage.format(listen=default_listen_command())
        elif cid == 'perm_decide':
            decide = '|'.join(present.approval_cmd(v) for v in ('allow', 'always', 'deny')) + ' pN'
            usage = usage.format(decide=decide)
        elif cid in ('approve', 'reject'): usage = usage.format(cmd=present.approval_cmd(cid, '短名#N'))
        m = re.match(r'(/[A-Za-z][A-Za-z0-9_-]*)', usage)
        if m: out.add(m.group(1))
    return out


def approval_slash_tokens():
    present = load_module('featmap_present', ROOT / 'app' / 'present.py')
    return {present.approval_cmd(v) for v in ('allow', 'always', 'deny', 'approve', 'reject')}


def implementation_slash_tokens():
    """service_command/task_command/v2_command 里真的截住的 slash。补 help 登记表没写进去的直接命令（现在有 /tree、/undo）。"""
    tree = ast.parse((ROOT / 'app' / 'bridge_commands.py').read_text(encoding='utf-8'), 'app/bridge_commands.py')
    out = set()

    def slash_const(node):
        return isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r'/[a-z][a-z0-9_-]*', node.value)

    def is_text(node):
        return isinstance(node, ast.Name) and node.id == 'text'

    class Scan(ast.NodeVisitor):
        def visit_Compare(self, node):
            if any(isinstance(op, ast.Eq) for op in node.ops):
                vals = [node.left] + node.comparators
                if any(is_text(x) for x in vals):
                    for x in vals:
                        if slash_const(x): out.add(x.value)
            if any(isinstance(op, ast.In) for op in node.ops) and is_text(node.left):
                for comp in node.comparators:
                    if isinstance(comp, (ast.Tuple, ast.List)):
                        for x in comp.elts:
                            if slash_const(x): out.add(x.value)
            self.generic_visit(node)

        def visit_Call(self, node):
            if (isinstance(node.func, ast.Attribute) and node.func.attr == 'startswith'
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == 'text'):
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        m = re.fullmatch(r'(/[a-z][a-z0-9_-]*)\s*', arg.value)
                        if m: out.add(m.group(1))
            self.generic_visit(node)

    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in ('service_command', 'task_command', 'v2_command'):
            Scan().visit(fn)
    return out


def slash_inventory():
    """主人能发的斜杠命令：help 命令登记表和批准命令唯一拼法里的写法，加上 service_command/task_command/v2_command 实现里截住但帮助没写的直接命令。"""
    return sorted(help_slash_tokens() | approval_slash_tokens() | implementation_slash_tokens())


# 智能体内部协议，不作为主人功能单独进地图。删掉一条登记才算推进；新增登记会让 test_exemptions_shrink_only 红。
OPS_EXEMPT = {
    'task': '任务控制动词是智能体协议；主人入口 /task、任务主线和需求树行为已经验收，不为每个协议动词单写主人地图',
    'need': '需求树读写是智能体协议；主人入口 /tree、/task move/void 验收上层行为，不为每个协议动词单写主人地图',
    'agents': 'tasks.py agents 是任务内选智能体的协议；主人入口 /model、/agents 验收上层行为',
    'skillhub': 'skillhub 是技能分发的水管，不是主人直接使用的功能；完整性由专门行为测试验收',
}
OPS_EXEMPT_BASELINE = 4   # 只许减

# 这些 tasks.py 子命令的动词本身就是功能面：按命令登记该写进哪份地图。新动词自动归入同一份，漏条目即红。
OPS_FEATURE_FILES = {
    'sched': 'schedules.md',
    'trigger': 'schedules.md',
    'member': 'members.md',
    'line': 'members.md',
    'watch': 'webhook.md',
    'hook': 'webhook.md',
    'project': 'projects.md',
    'grant': 'grants.md',
}

SLASH_FEATURE_FILES = {
    '/projects': 'projects.md',
    '/talk': 'talk.md', '/back': 'talk.md',
    '/schedules': 'schedules.md', '/schedule': 'schedules.md',
    '/perms': 'perms.md', '/allow': 'perms.md', '/always': 'perms.md', '/deny': 'perms.md', '/approve': 'perms.md', '/reject': 'perms.md',
}

# 命令登记表收不进来的关键变体和验收点；不是另抄一张命令表，只是对账时额外要求的地图条目。
EXTRA_REQUIRED = {
    'slash-stop-all': ('/stop 全部', 'slash-commands.md'),
    'slash-resume-all': ('/resume 全部', 'slash-commands.md'),
    'upgrade-receipt': ('升级回执', 'slash-commands.md'),
}


def subject_section(path):
    text = path.read_text(encoding='utf-8') if path.exists() else ''
    m = re.search(r'^## 子功能\s*\n(?P<body>.*?)(?=^##\s|\Z)', text, re.M | re.S)
    return m.group('body') if m else ''


def coverage_rows():
    rows = []
    for op, verb, label in ops_inventory():
        if op in OPS_EXEMPT: continue
        target = OPS_FEATURE_FILES.get(op)
        rows.append((f'op:{op}:{verb}', label, target, f'`{label}`'))
    for cmd in slash_inventory():
        target = SLASH_FEATURE_FILES.get(cmd, 'slash-commands.md')
        rows.append((f'slash:{cmd}', cmd, target, f'`{cmd}`'))
    for key, (label, target) in EXTRA_REQUIRED.items():
        rows.append((f'extra:{key}', label, target, f'`{label}`'))
    return rows


class FeatureMapRatchet(unittest.TestCase):
    def test_feature_map_covers_command_surface(self):
        missing = []
        sections = {}
        for key, label, target, marker in coverage_rows():
            if not target:
                missing.append(f'{label}：没有登记该写进哪份地图；在 tests/test_featmap_ratchet.py 的 OPS_FEATURE_FILES 或 SLASH_FEATURE_FILES 登记')
                continue
            path = FEATURES / target
            if target not in sections: sections[target] = subject_section(path)
            if marker not in sections[target]:
                missing.append(f'{label}：写进 .agents/skills/verify-yonty-bot/features/{target} 的“## 子功能”，条目里带 {marker}')
        self.assertEqual([], missing, '功能地图缺这些条目：\n' + '\n'.join(missing))


    def test_documented_commands_exist_in_code(self):
        """反向对账：地图里写进反引号的 tasks.py 子命令、--do 动词和斜杠命令，代码里没有也要红，并报文件和行号。"""
        self.assertEqual([], reverse_mismatches())

    def test_reverse_check_catches_removed_split_with_file_and_line(self):
        """模拟代码里删掉 project --do split：地图还活着的这一条要被点出文件和行号。"""
        import tempfile
        entries = [x for x in ops_command_inventory() if x[:2] != ('project', 'split')]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'projects.md').write_text((FEATURES / 'projects.md').read_text(encoding='utf-8'), encoding='utf-8')
            bad = reverse_mismatches(root, entries)
        self.assertTrue(any('projects.md:' in x and '--do split' in x for x in bad), '要点出 projects.md 里的 split 死条目：' + repr(bad))

    def test_schedule_marker_keeps_operand(self):
        """/schedule 的地图条目要保留操作数写法；覆盖规则认带操作数的反引号标记。"""
        body = subject_section(FEATURES / 'schedules.md')
        self.assertIn('`/schedule 短名#SN`', body)
        self.assertTrue(has_marker(body, '/schedule'), '带操作数的 `/schedule 短名#SN` 要算覆盖了 /schedule')

    def test_ops_without_do_join_reconciliation_by_command_name(self):
        """没有 --do 的 tasks.py 子命令也是服务命令面：低成本按子命令名纳入对账，不再靠口头清单。"""
        ops = load_module('featmap_ops', ROOT / 'app' / 'ops.py')
        plain = sorted(name for name, spec in ops.OPS.items() if 'do' not in spec['args'])
        self.assertEqual(23, len(plain), '无 --do 子命令数量变了：先看该不该进对账，再改这个断言')
        covered = {key.split(':', 1)[1] for key, _label, _target, _marker in coverage_rows() if key.startswith('plain:')}
        self.assertEqual(set(plain), covered, '无 --do 子命令要按命令名进对账；缺：' + ', '.join(sorted(set(plain) - covered)))

    def test_exemptions_shrink_only(self):
        ops_verbs = {op for op, _verb, _label in ops_inventory()}
        unknown = sorted(set(OPS_EXEMPT) - ops_verbs)
        self.assertEqual([], unknown, '豁免登记里有已经没有 --do 动词的命令，应删掉登记：' + ', '.join(unknown))
        self.assertEqual(len(OPS_EXEMPT), OPS_EXEMPT_BASELINE, 'tasks.py 豁免登记条数和基线不一致：减少时把基线一起调小，变多说明在靠豁免绕开补地图')

    def test_inventory_sources_still_unique(self):
        """ OPS 和 help 表仍能被静态读出；读不出就是唯一来源坏了，不许在测试里手抄。"""
        self.assertTrue(ops_inventory(), 'app/ops.py 的 OPS 没读出任何 --do 动词')
        self.assertTrue(slash_inventory(), 'help 表、批准命令拼法和实现扫描都没读出任何斜杠命令')
        self.assertIn('/help', slash_inventory())
        self.assertIn('/allow', slash_inventory())
        self.assertIn(default_listen_command(), slash_inventory())
        self.assertIn('/tree', slash_inventory())
        self.assertIn('/undo', slash_inventory())
        self.assertNotIn('/webhook', slash_inventory())
        self.assertIn(('project', 'merge', 'tasks.py project --do merge'), ops_inventory())

    def test_documented_slash_still_known_to_bridge(self):
        """help 表和批准命令拼法写出的 slash 要在 KNOWN_SLASH_TOKENS：不然写错参数时会被当成陌生命令。"""
        known = set(bridge_literal('KNOWN_SLASH_TOKENS'))
        missing = sorted((help_slash_tokens() | approval_slash_tokens()) - known)
        self.assertEqual([], missing, 'help/批准命令拼出了 KNOWN_SLASH_TOKENS 没有的 slash：' + ', '.join(missing))

    def test_feature_file_mappings_have_live_commands(self):
        """目标文件登记也要对账：命令删掉后留下死登记，下一个人会以为这里还管着命令面。"""
        ops_live = {op for op, _verb, _label in ops_inventory()}
        stale_ops = sorted(set(OPS_FEATURE_FILES) - ops_live)
        stale_slash = sorted(set(SLASH_FEATURE_FILES) - set(slash_inventory()))
        self.assertEqual([], stale_ops, 'OPS_FEATURE_FILES 里有已不存在命令的死登记：' + ', '.join(stale_ops))
        self.assertEqual([], stale_slash, 'SLASH_FEATURE_FILES 里有已不存在命令的死登记：' + ', '.join(stale_slash))


if __name__ == '__main__':
    unittest.main()
