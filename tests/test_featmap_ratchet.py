"""功能地图对账棘轮：命令面从代码登记表现算，features/ 里缺一条或写一条死命令都红。

Input:  app/ops.py 的 OPS（tasks.py 子命令和 --do 动词唯一来源）、app/slash_registry.py 的 COMMAND_REGISTRY（斜杠命令唯一来源）、
        app/present.py 的批准命令拼法、.agents/skills/verify-yonty-bot/features/
Output: unittest 结果
Pos:    静态棘轮。功能地图条目只看各文件“## 子功能”一节：命令写在代码块、_ctl_ 操作里都不算数；
        反引号里的 tasks.py/斜杠命令（可带操作数）也反向对代码登记表，错死条目报文件行号；
        确属智能体内部协议、不由主人功能地图单独验的 --do 命令登记在 OPS_EXEMPT 并写清为什么，条数只许减。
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


def plain_ops_names():
    """没有固定 --do 动词表的子命令名：OPS 现算，测试和覆盖行用同一份。"""
    ops = load_module('featmap_ops', ROOT / 'app' / 'ops.py')
    return sorted(name for name, spec in ops.OPS.items() if not ops.choices(spec['args'].get('do', {})))


def ops_command_inventory():
    """tasks.py 命令面：有 --do 的按动词一行；没有固定 --do 动词表的按子命令名一行。OPS 仍是唯一来源。"""
    ops = load_module('featmap_ops', ROOT / 'app' / 'ops.py')
    rows = []
    for name, spec in ops.OPS.items():
        verbs = ops.choices(spec['args'].get('do', {}))
        if verbs:
            for verb in verbs: rows.append((name, str(verb), f'tasks.py {name} --do {verb}'))
        else:
            rows.append((name, None, f'tasks.py {name}'))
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


def slash_registry():
    """斜杠命令唯一登记表：功能地图的 slash 命令面从这里读，不再从帮助表和实现扫描各拼一份。"""
    return load_module('featmap_slash_registry', ROOT / 'app' / 'slash_registry.py')


def registry_slash_tokens():
    sreg = slash_registry()
    return {tok for _cid, tok, _row in sreg.slash_rows()}


def slash_feature_files():
    """slash -> 功能地图文件，也从唯一登记表的 feature 字段读。同一 token 的多行帮助（/member 两条）必须指同一份。"""
    out = {}
    for _cid, tok, row in slash_registry().slash_rows():
        if tok in out and out[tok] != row['feature']:
            raise AssertionError(f'{tok} 在登记表里指到两份地图：{out[tok]}、{row["feature"]}')
        out[tok] = row['feature']
    return out


def help_slash_tokens():
    """help 命令登记表里真正能发出去的 slash 写法：占位符按 help_usage 的同一份来源解开，不手抄。"""
    i18n = load_module('featmap_i18n', ROOT / 'app' / 'i18n.py')
    present = load_module('featmap_present', ROOT / 'app' / 'present.py')
    out = set()
    for cid, spec in slash_registry().COMMAND_REGISTRY.items():
        if not spec.get('help'): continue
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
    """主人能发的斜杠命令：唯一登记表里的 token。批准动词和旁听命令在表里登记动态来源，默认写法现算。"""
    return sorted(registry_slash_tokens())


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


# 没有 --do 的子命令按命令名对账。它们不是主人手敲的入口，但都是智能体请服务办事的命令面；
# 集中进 agent-ops.md，schedule 同时属于定时功能。新增命令默认归 agent-ops.md，确实不该进地图才单独登记理由。
PLAIN_OPS_FEATURE_FILES = {'schedule': 'schedules.md'}
PLAIN_OPS_DEFAULT_FILE = 'agent-ops.md'

# EXTRA_REQUIRED 只登记“命令登记表的 token 收不进去、但主人地图必须单独验”的变体或结果。
# 它不是第二张命令表：每条都要写清为什么普通 `/命令` 覆盖行挡不住。加普通命令请改 app/slash_registry.py，不要加这里。
EXTRA_REQUIRED = {
    'slash-stop-all': {'label': '/stop 全部', 'feature': 'slash-commands.md', 'why': '全部停工是不带项目参数的同义写法，单有 /stop 条目挡不住这个入口被漏验'},
    'slash-resume-all': {'label': '/resume 全部', 'feature': 'slash-commands.md', 'why': '全部复工是不带项目参数的同义写法，单有 /resume 条目挡不住这个入口被漏验'},
    'upgrade-receipt': {'label': '升级回执', 'feature': 'slash-commands.md', 'why': '升级结果不是斜杠命令本身，而是事后给主人的回执；不写异常类名、说清版本和下一步'},
}


def subject_section_lines(path):
    """功能文件的“## 子功能”一节，带 1 起始行号；反向对账报错要指到这一行。"""
    lines = (path.read_text(encoding='utf-8') if path.exists() else '').splitlines()
    inside = False
    for lineno, line in enumerate(lines, 1):
        if re.match(r'^##\s', line):
            if line.rstrip() == '## 子功能':
                inside = True
                continue
            if inside: break
        elif inside:
            yield lineno, line


def subject_section(path):
    return '\n'.join(line for _lineno, line in subject_section_lines(path)) + '\n'


def has_marker(section, marker):
    """反引号标记可以带操作数：`/schedule 短名#SN` 算 `/schedule`，但不许把 `/schedules` 错算成 `/schedule`。"""
    return re.search('`' + re.escape(marker) + r'(?:\s[^`]*)?`', section) is not None


def command_mentions(feature_root=FEATURES):
    """地图“子功能”里反引号写出的命令。带操作数的写法只取命令本体对账；别的东西（参数、路径）不看。"""
    root = Path(feature_root)
    for path in sorted(root.glob('*.md')):
        try: rel = path.relative_to(ROOT).as_posix()
        except ValueError: rel = path.relative_to(root).as_posix()
        for lineno, line in subject_section_lines(path):
            for span in re.findall(r'`([^`\n]+)`', line):
                text = span.strip()
                m = re.match(r'^tasks\.py\s+([A-Za-z0-9_-]+)(?:\s+.+)?$', text)
                if m:
                    dm = re.search(r'(?:^|\s)--do(?:\s+(\S+))?', text)
                    verb = (dm.group(1) or '') if dm else None
                    yield {'kind': 'op', 'op': m.group(1), 'verb': verb, 'text': text, 'file': rel, 'line': lineno}
                    continue
                m = re.match(r'^(/[A-Za-z][A-Za-z0-9_-]*)(?:\s+.+)?$', text)
                if m:
                    yield {'kind': 'slash', 'slash': m.group(1), 'text': text, 'file': rel, 'line': lineno}


def reverse_mismatches(feature_root=FEATURES, ops_entries=None, slash_tokens=None):
    """反向对账：地图写了、代码登记表没有的命令。返回带文件和行号的错误文字。"""
    entries = list(ops_command_inventory() if ops_entries is None else ops_entries)
    commands = {op for op, _verb, _label in entries}
    verbs = {(op, verb) for op, verb, _label in entries if verb is not None}
    slashes = set(slash_inventory() if slash_tokens is None else slash_tokens)
    bad = []
    for x in command_mentions(feature_root):
        where = f"{x['file']}:{x['line']}"
        if x['kind'] == 'slash':
            if x['slash'] not in slashes:
                bad.append(f"{where}：地图写了 `{x['text']}`，代码命令登记表没有 {x['slash']}")
        elif x['op'] not in commands:
            bad.append(f"{where}：地图写了 `{x['text']}`，OPS 没有 tasks.py {x['op']} 这个子命令")
        elif x['verb'] is not None and (x['op'], x['verb']) not in verbs:
            bad.append(f"{where}：地图写了 `{x['text']}`，OPS 没有 tasks.py {x['op']} --do {x['verb']}")
    return bad


def slash_usage_variants():
    """登记表里标了 map_usage 的行（/task 的存档后清）：地图按帮助里的整条写法单独验一条。写法从这一行的帮助文字键现读，不在两边各抄一份。"""
    i18n = load_module('featmap_i18n_usage', ROOT / 'app' / 'i18n.py')
    return [(cid, i18n.TEXT[row['usage']]['zh'], row['feature']) for cid, _tok, row in slash_registry().slash_rows() if row.get('map_usage')]


def coverage_rows():
    rows = []
    for op, verb, label in ops_inventory():
        if op in OPS_EXEMPT: continue
        target = OPS_FEATURE_FILES.get(op)
        rows.append((f'op:{op}:{verb}', label, target, f'`{label}`'))
    for op in plain_ops_names():
        label = f'tasks.py {op}'
        target = PLAIN_OPS_FEATURE_FILES.get(op, PLAIN_OPS_DEFAULT_FILE)
        rows.append((f'plain:{op}', label, target, f'`{label}`'))
    features = slash_feature_files()
    for cmd in slash_inventory():
        rows.append((f'slash:{cmd}', cmd, features.get(cmd), f'`{cmd}`'))
    for cid, label, feature in slash_usage_variants():
        rows.append((f'slash:{cid}', label, feature, f'`{label}`'))
    for key, spec in EXTRA_REQUIRED.items():
        rows.append((f'extra:{key}', spec['label'], spec['feature'], f"`{spec['label']}`"))
    return rows


def uncovered_labels(root):
    """按覆盖行找出 root 这份地图里缺的条目。测试拿它验“地图删一条，棘轮就点出这一条”。"""
    sections = {}
    out = []
    for _key, label, target, _marker in coverage_rows():
        if not target: continue
        if target not in sections: sections[target] = subject_section(Path(root) / target)
        if not has_marker(sections[target], label): out.append(label)
    return out


class FeatureMapRatchet(unittest.TestCase):
    def test_feature_map_covers_command_surface(self):
        missing = []
        sections = {}
        for key, label, target, marker in coverage_rows():
            if not target:
                missing.append(f'{label}：没有登记该写进哪份地图；在 app/slash_registry.py 的 feature 字段或 tests/test_featmap_ratchet.py 的 OPS_FEATURE_FILES 登记')
                continue
            path = FEATURES / target
            if target not in sections: sections[target] = subject_section(path)
            if not has_marker(sections[target], label):
                missing.append(f'{label}：写进 .agents/skills/verify-yonty-bot/features/{target} 的“## 子功能”，条目里带 {marker}')
        self.assertEqual([], missing, '功能地图缺这些条目：\n' + '\n'.join(missing))

    def test_operand_variants_come_from_registry_not_extra_required(self):
        """带操作数的子命令写法从登记表（map_usage 行的帮助文字）读：地图里删掉“存档后清”那一条要红；EXTRA_REQUIRED 里不许再为它另加例外。"""
        variants = {label for key, label, _target, _marker in coverage_rows() if key.startswith('slash:task_clean_archive')}
        self.assertEqual({'/task clean 短名#N 存档后清'}, variants)
        self.assertEqual([], [k for k in EXTRA_REQUIRED if '存档后清' in EXTRA_REQUIRED[k]['label']], '子命令的地图条目在 app/slash_registry.py 登记，不要加进 EXTRA_REQUIRED')
        src = (FEATURES / 'slash-commands.md').read_text(encoding='utf-8')
        self.assertIn('`/task clean 短名#N 存档后清`', src, '地图里本来就该有这一条')
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for path in FEATURES.glob('*.md'): shutil.copy(path, root / path.name)
            self.assertEqual([], uncovered_labels(root), '现在的地图不该缺条目')
            (root / 'slash-commands.md').write_text(src.replace('`/task clean 短名#N 存档后清`', '`/task clean 短名#N`'), encoding='utf-8')
            self.assertEqual(['/task clean 短名#N 存档后清'], uncovered_labels(root), '地图删了存档后清这一条，棘轮要点出它，别的条目不受影响')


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



    def test_reverse_check_reads_do_wherever_it_appears(self):
        """地图条目带别的操作数时，--do 不在第一个参数也照样对账。"""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'x.md').write_text('# x\n\n## 子功能\n\n- `tasks.py project --source shop --do split`：拆回\n', encoding='utf-8')
            self.assertEqual([], reverse_mismatches(root))
            entries = [x for x in ops_command_inventory() if x[:2] != ('project', 'split')]
            self.assertTrue(reverse_mismatches(root, entries), '删掉 split 后，哪怕 --do 后面还有别的参数也要红')

    def test_reverse_check_catches_removed_slash_with_file_and_line(self):
        """模拟代码登记表删掉 /stop：地图还活着的这一条也要被点出文件和行号。"""
        import tempfile
        slashes = [x for x in slash_inventory() if x != '/stop']
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'slash-commands.md').write_text((FEATURES / 'slash-commands.md').read_text(encoding='utf-8'), encoding='utf-8')
            bad = reverse_mismatches(root, slash_tokens=slashes)
        self.assertTrue(any('slash-commands.md:' in x and '/stop' in x for x in bad), '要点出 slash-commands.md 里的 /stop 死条目：' + repr(bad))

    def test_schedule_marker_keeps_operand(self):
        """/schedule 的地图条目要保留操作数写法；覆盖规则认带操作数的反引号标记。"""
        body = subject_section(FEATURES / 'schedules.md')
        self.assertIn('`/schedule 短名#SN`', body)
        self.assertTrue(has_marker(body, '/schedule'), '带操作数的 `/schedule 短名#SN` 要算覆盖了 /schedule')

    def test_ops_without_do_join_reconciliation_by_command_name(self):
        """没有 --do 的 tasks.py 子命令也是服务命令面：低成本按子命令名纳入对账，不再靠口头清单。"""
        plain = plain_ops_names()
        self.assertEqual(23, len(plain), '无 --do 子命令数量变了：先看该不该进对账，再改这个断言')
        covered = {key.split(':', 1)[1] for key, _label, _target, _marker in coverage_rows() if key.startswith('plain:')}
        self.assertEqual(set(plain), covered, '无 --do 子命令要按命令名进对账；缺：' + ', '.join(sorted(set(plain) - covered)))

    def test_exemptions_shrink_only(self):
        ops_verbs = {op for op, _verb, _label in ops_inventory()}
        unknown = sorted(set(OPS_EXEMPT) - ops_verbs)
        self.assertEqual([], unknown, '豁免登记里有已经没有 --do 动词的命令，应删掉登记：' + ', '.join(unknown))
        self.assertEqual(len(OPS_EXEMPT), OPS_EXEMPT_BASELINE, 'tasks.py 豁免登记条数和基线不一致：减少时把基线一起调小，变多说明在靠豁免绕开补地图')

    def test_inventory_sources_still_unique(self):
        """OPS 和斜杠命令登记表仍能被静态读出；读不出就是唯一来源坏了，不许在测试里手抄。"""
        self.assertTrue(ops_inventory(), 'app/ops.py 的 OPS 没读出任何 --do 动词')
        self.assertTrue(slash_inventory(), '斜杠命令唯一登记表没读出任何命令')
        self.assertIn('/help', slash_inventory())
        self.assertIn('/allow', slash_inventory())
        self.assertIn(default_listen_command(), slash_inventory())
        self.assertEqual([], sorted(implementation_slash_tokens() - registry_slash_tokens()), '实现里硬编码截住的 slash 没进唯一登记表')
        self.assertIn('/tree', slash_inventory())
        self.assertIn('/undo', slash_inventory())
        self.assertIn('/webhook', slash_inventory())
        self.assertIn(('project', 'merge', 'tasks.py project --do merge'), ops_inventory())

    def test_documented_slash_still_known_to_bridge(self):
        """帮助和批准命令拼法写出的 slash 都要进唯一登记表；bridge 的 KNOWN_SLASH_TOKENS 也从同一份表现算。"""
        registered = registry_slash_tokens()
        missing = sorted((help_slash_tokens() | approval_slash_tokens()) - registered)
        self.assertEqual([], missing, 'help/批准命令拼出了唯一登记表没有的 slash：' + ', '.join(missing))
        src = (ROOT / 'app' / 'bridge_commands.py').read_text(encoding='utf-8')
        self.assertIn('sreg.slash_rows', src, 'bridge 的已知 slash 要从唯一登记表现算，不许另抄一张表')

    def test_feature_file_mappings_have_live_commands(self):
        """目标文件登记也要对账：命令删掉后留下死登记，下一个人会以为这里还管着命令面。"""
        ops_live = {op for op, _verb, _label in ops_command_inventory()}
        stale_ops = sorted((set(OPS_FEATURE_FILES) | set(PLAIN_OPS_FEATURE_FILES)) - ops_live)
        stale_slash = sorted(set(slash_feature_files()) - set(slash_inventory()))
        self.assertEqual([], stale_ops, 'OPS_FEATURE_FILES 里有已不存在命令的死登记：' + ', '.join(stale_ops))
        self.assertEqual([], stale_slash, '斜杠登记表的 feature 里有已不存在命令的死登记：' + ', '.join(stale_slash))


if __name__ == '__main__':
    unittest.main()
