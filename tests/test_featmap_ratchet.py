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
import tempfile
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
    'secret': 'members.md',
}


# 没有 --do 的子命令按命令名对账。它们不是主人手敲的入口，但都是智能体请服务办事的命令面；
# 集中进 agent-ops.md，schedule 同时属于定时功能。新增命令默认归 agent-ops.md，确实不该进地图才单独登记理由。
PLAIN_OPS_FEATURE_FILES = {'schedule': 'schedules.md', 'fetch': 'fetchrepo.md', 'chatlog': 'group-source.md'}
PLAIN_OPS_DEFAULT_FILE = 'agent-ops.md'

# EXTRA_REQUIRED 只登记“命令登记表的 token 收不进去、但主人地图必须单独验”的变体或结果。
# 它不是第二张命令表：每条都要写清为什么普通 `/命令` 覆盖行挡不住。加普通命令请改 app/slash_registry.py，不要加这里。
EXTRA_REQUIRED = {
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
        self.assertEqual(27, len(plain), '无 --do 子命令数量变了：先看该不该进对账，再改这个断言')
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


# ---------- 功能层对账：配置键、CHANGELOG 未发布段、ctl 子命令 ----------

def features_full_text():
    """功能地图全文（所有文件所有节，不只子功能）：关键词对账在全文里找，覆盖行仍只看子功能。"""
    return '\n'.join(p.read_text(encoding='utf-8') for p in sorted(FEATURES.glob('*.md')))


COVERS_RE = re.compile(r'^<!--\s*covers:\s*(.*?)\s*-->\s*$')
COVER_TOKEN_RE = re.compile(r'^[a-z0-9][a-z0-9._-]*$')


def feature_covers(feature_root=FEATURES):
    """每份功能地图（除 README）顶部的 covers: 语义登记。返回 ({文件名: [主题]}, [错误文字])。
    格式固定为标题下元信息块里一行 <!-- covers: 主题, 主题 -->，主题只写小写字母数字和 ._-，不能重复、不能空壳。"""
    root = Path(feature_root)
    out, errors, seen = {}, [], {}
    for path in sorted(root.glob('*.md')):
        if path.name == 'README.md': continue
        lines = path.read_text(encoding='utf-8').splitlines()
        found = []
        for lineno, line in enumerate(lines, 1):
            m = COVERS_RE.match(line.strip())
            if m: found.append((lineno, m.group(1)))
        if len(found) != 1:
            errors.append(f'{path.name}：要正好一行 <!-- covers: 主题, … -->（现在 {len(found)} 行）')
            continue
        lineno, raw = found[0]
        if lineno > 12:
            errors.append(f'{path.name}:{lineno}：covers 要写在标题下的固定元信息块里（前 12 行内）')
        topics = [x.strip() for x in raw.split(',') if x.strip()]
        if not topics:
            errors.append(f'{path.name}:{lineno}：covers 是空壳，至少声明一个负责的主题')
            continue
        bad = [x for x in topics if not COVER_TOKEN_RE.match(x)]
        if bad:
            errors.append(f'{path.name}:{lineno}：covers 主题格式不对（{bad}），只写小写字母数字和 ._-')
        for topic in topics:
            if topic in seen and seen[topic] != path.name:
                errors.append(f'{path.name}:{lineno}：covers 主题 {topic} 已被 {seen[topic]} 认领，专属主题不能跨文件重复')
            else:
                seen[topic] = path.name
        out[path.name] = topics
    return out, errors


def all_covers(feature_root=FEATURES):
    covers, _errors = feature_covers(feature_root)
    return {t for ts in covers.values() for t in ts}


def marker_in_subject(marker, body):
    """单个地图的“## 子功能”里精确出现：斜杠命令和 tasks.py 子命令认反引号标记，配置键/主题词认正文里的完整词。"""
    if marker.startswith('/') or marker.startswith('tasks.py '):
        return has_marker(body, marker)
    return re.search(r'(?<![A-Za-z0-9_.-])' + re.escape(marker) + r'(?![A-Za-z0-9_.-])', body) is not None


PITFALL_HEADING = '## 容易看错的地方'
# 只认真实的小写功能标记（如 （grpboard63））；全大写缩写（SHA256）、（HTTP2）不是功能标记。
FEATURE_TAG_RE = re.compile(r'[（(][a-z][a-z0-9_-]*\d{2,}[）)]')


def appended_pitfall_entries(feature_root=FEATURES):
    """功能地图结构守卫：功能条目必须写在“## 子功能”里，不能挂在“## 容易看错的地方”末尾。
    两条都查：空行隔开的新 bullet 块（不是紧接代码块的那种正常排版），以及带小写功能标记（如 （grpboard63））的 bullet；
    全大写缩写（如 （SHA256）、（HTTP2））不算功能标记；不依赖 CHANGELOG [未发布] 是否为空。返回带文件和行号的错误文字。"""
    root = Path(feature_root)
    bad = []
    for path in sorted(root.glob('*.md')):
        if path.name == 'README.md': continue
        lines = path.read_text(encoding='utf-8').splitlines()
        start = next((i for i, line in enumerate(lines) if line.strip() == PITFALL_HEADING), None)
        if start is None: continue
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith('## ')), len(lines))
        in_fence = blank_since_bullet = after_fence = seen_bullet = False
        for i in range(start + 1, end):
            line = lines[i]
            stripped = line.strip()
            if stripped.startswith('```'):
                in_fence = not in_fence
                blank_since_bullet = False
                after_fence = not in_fence
                continue
            if in_fence: continue
            if not stripped:
                blank_since_bullet = True
                continue
            is_bullet = re.match(r'[-*]\s', line) is not None
            if is_bullet and seen_bullet and blank_since_bullet and not after_fence:
                bad.append(f'{path.name}:{i + 1}：功能条目不能挂在“{PITFALL_HEADING}”末尾（应写进“## 子功能”）：{line[:60]}')
            if is_bullet and FEATURE_TAG_RE.search(line):
                bad.append(f'{path.name}:{i + 1}：功能条目标记应写在“## 子功能”：{line[:60]}')
            if is_bullet: seen_bullet = True
            blank_since_bullet = False
            after_fence = False
    return bad


def trace_markers_in_subject(marker, feature_root=FEATURES):
    """命令/配置键在任意地图的“## 子功能”里精确出现：斜杠命令和 tasks.py 子命令认反引号标记，配置键认正文里的完整词。"""
    root = Path(feature_root)
    for path in sorted(root.glob('*.md')):
        if marker_in_subject(marker, subject_section(path)): return True
    return False


PY_FILE_RE = re.compile(r'^[A-Za-z0-9_./-]+\.py$')          # 反引号里的 .py 文件名不是配置键
VERSION_RE = re.compile(r'^v?\d+(?:\.\d+)+(?:[-+][A-Za-z0-9._-]+)?$')   # 版本号不是配置键


def changelog_entry_markers(entry):
    """CHANGELOG 条目里能拿来精确对账的标识：/斜杠命令、tasks.py 子命令、点分或下划线配置键/标识，以及纯主题词。
    普通函数名这类泛化反引号词不直接认成命令面；.py 文件名和版本号也不算配置键（否则功能地图正文里的
    tasks.py 之类会让只写了文件名的条目必然命中放行）；只有它正好是某份地图 covers 里声明的专属主题才算命中。"""
    out = []
    for tok in re.findall(r'`([^`]+)`', entry):
        t = tok.strip()
        if len(t) < 2 or PY_FILE_RE.match(t) or VERSION_RE.match(t): continue
        m = re.match(r'^(/[A-Za-z][A-Za-z0-9_-]*)', t)
        if m:
            out.append(('command', m.group(1))); continue
        m = re.match(r'^tasks\.py\s+([A-Za-z0-9_-]+)(?:\s+--do\s+([A-Za-z0-9_-]+))?', t)
        if m:
            out.append(('command', f'tasks.py {m.group(1)}' + (f' --do {m.group(2)}' if m.group(2) else ''))); continue
        if re.fullmatch(r'[A-Za-z0-9_]+(?:[.-][A-Za-z0-9_]+)+', t) and re.search(r'[A-Za-z]', t):
            out.append(('key', t)); continue
        if re.fullmatch(r'[a-z0-9][a-z0-9._-]*', t):
            out.append(('topic', t))
    return out


def unreleased_missing(feature_root=FEATURES, entries=None, anchors=None, exempt=None):
    """CHANGELOG 未发布段对账：条目里的命令/配置键要在某份地图“## 子功能”里精确出现，或主题正好在该地图 covers 登记里；
    没有可对账标识的条目必须由 CHANGELOG_ANCHORS 登记一个在 covers 或“## 子功能”里真正出现的关键词，或写明不改用户可见行为/登记例外。
    返回找不到出处的条目列表（不改用户可见行为的和例外不算）。"""
    root = Path(feature_root)
    covers = all_covers(root)
    anchors = CHANGELOG_ANCHORS if anchors is None else anchors
    exempt = CHANGELOG_EXEMPT if exempt is None else exempt
    entries = changelog_unreleased_entries() if entries is None else entries
    missing = []
    for entry in entries:
        if '不改用户可见行为' in entry: continue
        if entry in exempt: continue
        hit = False
        for kind, val in changelog_entry_markers(entry):
            if kind == 'command' and trace_markers_in_subject(val, root): hit = True; break
            if kind == 'key' and (val in covers or trace_markers_in_subject(val, root)): hit = True; break
            if kind == 'topic' and val in covers: hit = True; break
        if not hit:
            for prefix, anchor in anchors.items():
                if not entry.startswith(prefix): continue
                if anchor in covers or trace_markers_in_subject(anchor, root): hit = True; break
        if not hit:
            missing.append(f'{entry[:60]}：把这项功能的条目（带命令、配置键或声明的 covers 主题）写进 features/ 对应文件的“## 子功能”或 covers；条目没有可对账标识时在 CHANGELOG_ANCHORS 按开头登记一个在 covers 或子功能里出现的关键词；确不改用户可见行为的在条目里写明或登记 CHANGELOG_EXEMPT')
    return missing


def ctl_subcommands():
    """ctl 的子命令面：argparse 登记表是唯一来源，测试不抄一份。"""
    src = (ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'ctl').read_text(encoding='utf-8')
    return sorted(set(re.findall(r"add_parser\('([a-z][a-z0-9-]*)'", src)))


def config_doc_keys():
    """docs/config.md 表格第一列里用户能改的配置键（一节一个键；一行多键都收）。"""
    keys = []
    for line in (ROOT / 'docs' / 'config.md').read_text(encoding='utf-8').splitlines():
        if not line.startswith('|'): continue
        cells = line.split('|')
        if len(cells) < 3: continue
        keys += re.findall(r'`([^`]+)`', cells[1])
    return sorted(set(k for k in keys if re.fullmatch(r'[A-Za-z0-9_.*-]+', k) and k not in ('键',)))


def changelog_unreleased_entries():
    """CHANGELOG [未发布] 段的条目（- 开头的行）。"""
    text = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    m = re.search(r'## \[未发布\].*?\n(.*?)\n## \[', text, re.S)
    if not m: return []
    return [l.strip()[2:].strip() for l in m.group(1).splitlines() if l.strip().startswith('- ')]


# 配置键例外：用户能改但不该进主人功能地图的键，每条写清为什么，条数只许减。新键默认要进地图，不该进才登记。
CONFIG_KEY_EXEMPT = {
    # 旁听整块还没写进功能地图（features/README.md「还没写进地图」已列旁听），键随功能进图时撤掉对应行
    'ambient.command': '旁听未进地图（features/README.md 已列）', 'ambient.cooldown_min': '旁听未进地图（features/README.md 已列）',
    'ambient.enabled': '旁听未进地图（features/README.md 已列）', 'ambient.max_batch': '旁听未进地图（features/README.md 已列）',
    'ambient.poll_seconds': '旁听未进地图（features/README.md 已列）', 'ambient.quiet_seconds': '旁听未进地图（features/README.md 已列）',
    'ambient.rotate_turns': '旁听未进地图（features/README.md 已列）',
    # 渠道接入与卡片渲染整块还没写进功能地图：企微通道 README 已列；飞书渠道接入属安装部署面（docs/setup.md 管）
    'channels.feishu.apps': '渠道接入与卡片渲染整块未进地图', 'channels.feishu.cards': '渠道接入与卡片渲染整块未进地图',
    'channels.feishu.enabled': '渠道接入与卡片渲染整块未进地图', 'channels.feishu.gateway_fallback': '渠道接入与卡片渲染整块未进地图',
    'channels.feishu.stream_reply': '渠道接入与卡片渲染整块未进地图', 'channels.feishu.transport': '渠道接入与卡片渲染整块未进地图',
    'channels.wecom.credentials': '企微通道未进地图（features/README.md 已列）', 'channels.wecom.enabled': '企微通道未进地图（features/README.md 已列）',
    'channels.wecom.owner_userid': '企微通道未进地图（features/README.md 已列）',
    # 设备租约、飞书任务同步、云端执行、PR 自动评审、复盘：features/README.md「还没写进地图」已列的整块，键随功能进图
    'devices': '设备租约未进地图（features/README.md 已列）', 'gpu': 'gpu 调度随设备租约整块未进地图（features/README.md 已列）',
    'feishu_tasks.board.retro': '飞书任务同步未进地图（features/README.md 已列）', 'feishu_tasks.enabled': '飞书任务同步未进地图（features/README.md 已列）',
    'tasks.cloud.environment_id': '云端执行未进地图（features/README.md 已列）', 'tasks.cloud.models': '云端执行未进地图（features/README.md 已列）',
    'tasks.cloud.timeout_min': '云端执行未进地图（features/README.md 已列）',
    'tasks.review.skip_bots': 'PR 自动评审未进地图（features/README.md 已列）', 'tasks.review.skip_drafts': 'PR 自动评审未进地图（features/README.md 已列）',
    'retro.causes': '复盘未进地图（features/README.md 已列）',
}
CONFIG_KEY_EXEMPT_BASELINE = len(CONFIG_KEY_EXEMPT)   # 只许减

# CHANGELOG 条目的关键词锚：条目本身没有反引号锚（命令、配置键）时，按条目开头登记一个地图里必须找得到的关键词。
# 锚必须在功能地图全文里真的出现，所以这不是自证：地图没写这个功能，锚就跟着红。
CHANGELOG_ANCHORS = {}

# CHANGELOG 条目例外：确实不改用户可见行为、又不便在条目里写明（极少见），登记理由，条数只许减。
CHANGELOG_EXEMPT = {}
CHANGELOG_EXEMPT_BASELINE = 0   # 只许减

# ctl 子命令例外：不该写进 SKILL.md 的子命令（暂无）；登记理由，条数只许减。
CTL_EXEMPT = {}
CTL_EXEMPT_BASELINE = 0   # 只许减

# 权限请求执行器（app/bridge_perms.py 的 perm_execs()）-> 归属功能地图。键从代码现算，测试不手抄第二份全表；
# 新增执行器没在这里登记目标地图就红，目标地图的 covers 或“## 子功能”里没精确写出这个键也红。
PERM_EXEC_FEATURE_FILES = {
    'act': 'perms.md',
    'task': 'perms.md',
    'reg': 'perms.md',
    'grant': 'grants.md',
    'member': 'members.md',
    'psecret': 'perms.md',
    'sched': 'schedules.md',
    'schedupd': 'schedules.md',
    'schedread': 'schedules.md',
    'hook': 'webhook.md',
    'fetchrepo': 'fetchrepo.md',
    'mergepr': 'perms.md',
}
PERM_EXEC_EXEMPT = {}
PERM_EXEC_EXEMPT_BASELINE = 0   # 只许减


def perm_exec_keys(source_path=None):
    """权限请求执行器键：从 app/bridge_perms.py 的 perm_execs() 返回字典直接 AST 解析，读不出就断言失败。"""
    path = Path(source_path) if source_path else ROOT / 'app' / 'bridge_perms.py'
    tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
    fn = next((n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'perm_execs'), None)
    if fn is None:
        raise AssertionError('app/bridge_perms.py 里没有 perm_execs()，读不出权限请求执行器键')
    for node in ast.walk(fn):
        if not isinstance(node, ast.Return): continue
        if not isinstance(node.value, ast.Dict):
            raise AssertionError('app/bridge_perms.py 的 perm_execs() 没有直接返回字典字面量，读不出权限请求执行器键')
        keys = []
        for key in node.value.keys:
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                raise AssertionError('app/bridge_perms.py 的 perm_execs() 返回字典有非字符串键，读不出权限请求执行器键')
            keys.append(key.value)
        if not keys:
            raise AssertionError('app/bridge_perms.py 的 perm_execs() 返回字典是空的，读不出权限请求执行器键')
        if len(set(keys)) != len(keys):
            raise AssertionError('app/bridge_perms.py 的 perm_execs() 返回字典有重复键：' + ', '.join(keys))
        return keys
    raise AssertionError('app/bridge_perms.py 的 perm_execs() 没有返回字典，读不出权限请求执行器键')


def perm_exec_missing(feature_root=FEATURES):
    """现算缺功能地图登记的权限请求执行器键：必须在目标地图的 covers 或“## 子功能”里精确出现。"""
    root = Path(feature_root)
    covers, _errors = feature_covers(root)
    missing = []
    for key in perm_exec_keys():
        if key in PERM_EXEC_EXEMPT: continue
        target = PERM_EXEC_FEATURE_FILES.get(key)
        if not target:
            missing.append(key); continue
        path = root / target
        if key in covers.get(target, []): continue
        if path.exists() and marker_in_subject(key, subject_section(path)): continue
        missing.append(key)
    return missing


def ctl_event_kinds(source_path=None):
    """ctl event 子命令 --kind 的 choices：从 ctl 源码 AST 解析，不手抄列表；读不出就断言失败。"""
    path = Path(source_path) if source_path else ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'ctl'
    tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
    parsers = {}   # 变量名 -> 当前赋给它的 sub.add_parser 子命令名（ctl 里反复用 p = sub.add_parser(...)）
    found = None
    nodes = sorted((n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.Expr))), key=lambda n: (n.lineno, n.col_offset))
    for node in nodes:
        if isinstance(node, ast.Assign):
            if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name): continue
            call = node.value
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'add_parser' and call.args): continue
            name = call.args[0]
            if isinstance(name, ast.Constant) and isinstance(name.value, str): parsers[node.targets[0].id] = name.value
            continue
        call = node.value
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'add_argument'): continue
        if not isinstance(call.func.value, ast.Name) or parsers.get(call.func.value.id) != 'event': continue
        if not call.args or not (isinstance(call.args[0], ast.Constant) and call.args[0].value == '--kind'): continue
        for kw in call.keywords:
            if kw.arg != 'choices': continue
            if not isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                raise AssertionError('ctl 的 event --kind choices 不是字面列表，读不出 kind')
            kinds = []
            for elt in kw.value.elts:
                if not (isinstance(elt, ast.Constant) and isinstance(elt.value, str)):
                    raise AssertionError('ctl 的 event --kind choices 有非字符串项，读不出 kind')
                kinds.append(elt.value)
            if not kinds:
                raise AssertionError('ctl 的 event --kind choices 是空的，读不出 kind')
            if found is not None and found != kinds:
                raise AssertionError('ctl 的 event --kind 有多处不一致的 choices：' + repr(found) + ' / ' + repr(kinds))
            found = kinds
    if not found:
        raise AssertionError('ctl 里没有 event 子命令的 --kind choices，读不出 kind')
    return found


def ctl_event_kind_doc_missing(doc_text, kinds=None):
    """ctl event --kind 的每个选择都要在 SKILL.md 里写得能照抄：`--kind <kind>`，或同一处把可选值明确列出来。"""
    kinds = ctl_event_kinds() if kinds is None else kinds
    missing = []
    for kind in kinds:
        if re.search(r'--kind\s+' + re.escape(kind) + r'(?![A-Za-z0-9_-])', doc_text): continue
        listed = False
        for line in doc_text.splitlines():
            for m in re.finditer(r"--kind\s+([^\s`']+)", line):
                if kind in re.split(r'[|/,，、]', m.group(1)):
                    listed = True; break
            if listed: break
        if not listed: missing.append(kind)
    return missing


class FeatureLayerRatchet(unittest.TestCase):
    def test_config_keys_in_feature_map_or_exempt(self):
        """docs/config.md 里用户能改的配置键：要么出现在功能地图（全文），要么登记例外写明为什么。"""
        body = features_full_text()
        missing, stale = [], sorted(set(CONFIG_KEY_EXEMPT) - set(config_doc_keys()))
        for key in config_doc_keys():
            if key in body or key in CONFIG_KEY_EXEMPT: continue
            missing.append(f'{key}：写进 .agents/skills/verify-yonty-bot/features/ 某份功能文件，或在该键不该进地图时登记进 tests/test_featmap_ratchet.py 的 CONFIG_KEY_EXEMPT 并写清为什么')
        self.assertEqual([], missing, 'config.json 用户配置键缺地图或例外登记：\n' + '\n'.join(missing))
        self.assertEqual([], stale, 'CONFIG_KEY_EXEMPT 里有 docs/config.md 已经没有的死登记：' + ', '.join(stale))
        self.assertLessEqual(len(CONFIG_KEY_EXEMPT), CONFIG_KEY_EXEMPT_BASELINE, '配置键例外只许减：变多说明在靠豁免绕开补地图')

    def test_changelog_unreleased_entries_traceable(self):
        """CHANGELOG [未发布] 每一条：反引号锚或登记锚至少一个能在功能地图全文找到；不改用户可见行为的条目写明这句话或登记例外。"""
        missing = unreleased_missing()
        self.assertEqual([], missing, 'CHANGELOG 未发布段有找不到功能地图出处的条目：\n' + '\n'.join(unreleased_missing()))
        live = changelog_unreleased_entries()
        stale = sorted(k for k in CHANGELOG_EXEMPT if k not in live)
        self.assertEqual([], stale, 'CHANGELOG_EXEMPT 里有未发布段已经没有的死登记')
        self.assertLessEqual(len(CHANGELOG_EXEMPT), CHANGELOG_EXEMPT_BASELINE, 'CHANGELOG 例外只许减')
        stale_a = sorted(k for k in CHANGELOG_ANCHORS if not any(e.startswith(k) for e in live))
        self.assertEqual([], stale_a, 'CHANGELOG_ANCHORS 里有对不上未发布段条目的死登记：' + ', '.join(stale_a))
        dead_a = sorted(k for k, a in CHANGELOG_ANCHORS.items()
                        if not (a in all_covers() or trace_markers_in_subject(a)))
        self.assertEqual([], dead_a, 'CHANGELOG_ANCHORS 里的锚在 covers 和“## 子功能”都找不到：' + ', '.join(dead_a))

    def test_subfeature_items_not_appended_after_pitfalls(self):
        """结构守卫：所有功能地图的“## 容易看错的地方”末尾不挂新功能条目（CHANGELOG 未发布段为空也要查）。"""
        self.assertEqual([], appended_pitfall_entries(),
                         '功能地图把新功能条目误挂在“## 容易看错的地方”：\n' + '\n'.join(appended_pitfall_entries()))

    def test_pitfall_append_guard_catches_regression(self):
        """负向自测：分别单独验证空行新 bullet 块、带小写功能标记的 bullet 被抓，含（SHA256）的正常说明不误报。"""
        import shutil
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for path in FEATURES.glob('*.md'): shutil.copy(path, root / path.name)
            self.assertEqual([], appended_pitfall_entries(root), '现在的地图不该报')
            target = root / 'group-source.md'

            def bad_for(extra):
                base = target.read_text(encoding='utf-8').rstrip()
                target.write_text(base + extra, encoding='utf-8')
                bad = appended_pitfall_entries(root)
                target.write_text(base + '\n', encoding='utf-8')
                return bad

            # (a) 空行隔开的新 bullet 块：没有功能标记也要抓
            bad = bad_for('\n\n- 群聊可见性统一口径：误挂的功能条目。\n')
            self.assertTrue(any('group-source.md' in x and '不能挂在' in x for x in bad),
                            '空行隔开的新 bullet 块要被结构守卫抓出：' + repr(bad))
            # (b) 紧接上一个 bullet（没有空行）也按功能标记抓
            bad = bad_for('\n- 群聊可见性统一口径（grpboard63）：误挂的功能条目。\n')
            self.assertTrue(any('group-source.md' in x and '标记' in x for x in bad),
                            '带小写功能标记的 bullet 要被结构守卫抓出：' + repr(bad))
            # (c) 全大写缩写不是功能标记，正常易错说明不误报
            bad = bad_for('\n- 摘要（SHA256）和协议（HTTP2）的说明，不是新功能条目。\n')
            self.assertEqual([], bad, '全大写缩写（SHA256）、（HTTP2）不能误判成功能标记：' + repr(bad))
            self.assertFalse(any('slash-commands.md' in x for x in bad), '别的地图不受影响：' + repr(bad))

    def test_feature_maps_declare_unique_covers(self):
        """每份功能地图（除 README）标题下都要有非空 covers: 语义登记行；专属主题不能跨文件重复认领，也不准留空壳。"""
        covers, errors = feature_covers()
        expected = {p.name for p in FEATURES.glob('*.md') if p.name != 'README.md'}
        self.assertEqual(expected, set(covers), '有功能地图缺 covers 或漏扫')
        self.assertEqual([], errors, 'covers 登记表有错：\n' + '\n'.join(errors))
        for name, topics in covers.items():
            self.assertTrue(topics, f'{name} covers 是空壳')
        self.assertIn('covers:', (FEATURES / 'README.md').read_text(encoding='utf-8'), 'features/README.md 要写明 covers 约定')

    def test_changelog_trace_is_semantic_not_generic_word_hit(self):
        """反例：CHANGELOG 条目只有一个泛化函数名，它只在旧正文里出现（不在 covers、不在“## 子功能”），新棘轮要抓出来；
        同一词登记进 covers 或子功能后才放行。"""
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for path in FEATURES.glob('*.md'): shutil.copy(path, root / path.name)
            (root / 'perms.md').write_text((root / 'perms.md').read_text(encoding='utf-8') + '\n\n`post_private_hits` 只在旧正文提过。\n', encoding='utf-8')
            entry = '修了公开仓库扫描：`post_private_hits` 边界收紧'
            self.assertTrue(unreleased_missing(root, [entry], {}, {}), '只在旧正文偶然出现的泛化词不能当功能地图出处')
            p = root / 'perms.md'
            p.write_text(p.read_text(encoding='utf-8').replace('<!-- covers: ', '<!-- covers: post_private_hits, ', 1), encoding='utf-8')
            self.assertEqual([], unreleased_missing(root, [entry], {}, {}), '在 covers 里明确认领主题后放行')

    def test_changelog_trace_rejects_py_filename_and_version_as_keys(self):
        """反例：未发布条目只写 `tasks.py` 或版本号，不算可对账标识；即使功能地图“## 子功能”正文里到处是 tasks.py，
        也必须判漏记，不能靠文件名必然命中放行。"""
        entry_py = '修复 `tasks.py` 里的一处输出。'
        self.assertEqual([], [v for k, v in changelog_entry_markers(entry_py) if k == 'key'], '.py 文件名不能当配置键')
        self.assertTrue(unreleased_missing(entries=[entry_py], anchors={}, exempt={}),
                        '只写 tasks.py 的未发布条目要判漏记，不能靠子功能正文里的 tasks.py 放行')
        self.assertEqual([], changelog_entry_markers('发版 `6.1.2` 和 `v6.1.2-rc1`。'),
                         '版本号形态不能当配置键或主题词')

    def test_current_feature_index_lists_every_map(self):
        """features/README.md 的编号索引列全每一份功能地图（23 份），一个不漏。"""
        import re
        listed = re.findall(r'^\d+\. \[[^]]+\]\(([^)]+\.md)\)', (FEATURES / 'README.md').read_text(encoding='utf-8'), re.M)
        actual = sorted(p.name for p in FEATURES.glob('*.md') if p.name != 'README.md')
        self.assertEqual(23, len(actual))
        self.assertEqual(actual, sorted(listed))
        self.assertEqual(listed, list(dict.fromkeys(listed)), '索引里不能重复列同一样')

    def test_ctl_subcommands_documented(self):
        """ctl 的每个子命令都要在 SKILL.md 里写得能照抄（ctl <子命令> 字样）；例外登记理由、只许减。"""
        doc = (ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'SKILL.md').read_text(encoding='utf-8')
        missing = []
        for sub in ctl_subcommands():
            if sub in CTL_EXEMPT: continue
            if not re.search(r'ctl\s+' + re.escape(sub) + r'\b', doc):
                missing.append(f'ctl {sub}：在 .agents/skills/verify-yonty-bot/SKILL.md 补可照抄的用法（参数、回执里看什么）')
        self.assertEqual([], missing, 'ctl 子命令缺 SKILL.md 文档：\n' + '\n'.join(missing))
        stale = sorted(set(CTL_EXEMPT) - set(ctl_subcommands()))
        self.assertEqual([], stale, 'CTL_EXEMPT 里有 ctl 已经没有的死登记：' + ', '.join(stale))
        self.assertLessEqual(len(CTL_EXEMPT), CTL_EXEMPT_BASELINE, 'ctl 例外只许减')

    def test_perm_exec_keys_covered_in_target_feature_map(self):
        """权限请求执行器键从 perm_execs() 现算：每个非豁免键都要在目标地图的 covers 或“## 子功能”里精确出现。"""
        keys = perm_exec_keys()
        self.assertTrue(keys, 'app/bridge_perms.py 的 perm_execs() 没读出任何权限请求执行器键')
        missing = perm_exec_missing()
        details = []
        for key in missing:
            target = PERM_EXEC_FEATURE_FILES.get(key)
            details.append(f'{key}：写进 {target} 的 covers 或“## 子功能”' if target
                           else f'{key}：没有登记该写进哪份地图；在 tests/test_featmap_ratchet.py 的 PERM_EXEC_FEATURE_FILES 登记')
        self.assertEqual([], missing, '权限请求执行器缺功能地图登记：\n' + '\n'.join(details))
        dead = sorted(set(PERM_EXEC_FEATURE_FILES) - set(keys))
        self.assertEqual([], dead, 'PERM_EXEC_FEATURE_FILES 里有已删除执行器的死登记：' + ', '.join(dead))
        dead_exempt = sorted(set(PERM_EXEC_EXEMPT) - set(keys))
        self.assertEqual([], dead_exempt, 'PERM_EXEC_EXEMPT 里有已删除执行器的死登记：' + ', '.join(dead_exempt))
        self.assertLessEqual(len(PERM_EXEC_EXEMPT), PERM_EXEC_EXEMPT_BASELINE, '权限请求执行器例外只许减：变多说明在靠豁免绕开补地图')

    def test_perm_exec_coverage_catches_missing_registration(self):
        """反例：临时目录复制 features/ 后从 perms.md 删掉 psecret 的登记，现算函数要精确点出它。"""
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for path in FEATURES.glob('*.md'): shutil.copy(path, root / path.name)
            self.assertEqual([], perm_exec_missing(root), '现在的地图不该缺权限请求执行器登记')
            map_path = root / 'perms.md'
            src = map_path.read_text(encoding='utf-8')
            changed = re.sub(r'(?<![A-Za-z0-9_.-])psecret(?![A-Za-z0-9_.-])', '', src)
            self.assertNotEqual(src, changed, 'perms.md 里本来要有 psecret 的执行器登记')
            map_path.write_text(changed, encoding='utf-8')
            self.assertEqual(['psecret'], perm_exec_missing(root), '地图删了 psecret 的登记，现算函数要点出它，别的执行器不受影响')

    def test_ctl_event_kinds_documented(self):
        """ctl event --kind 的 choices 从 ctl 现算：每个 kind 都要在 SKILL.md 里写得能照抄（--kind <kind> 或明确列出）。"""
        kinds = ctl_event_kinds()
        self.assertTrue(kinds, 'ctl event --kind 没读出任何 choices')
        doc = (ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'SKILL.md').read_text(encoding='utf-8')
        missing = ctl_event_kind_doc_missing(doc, kinds)
        self.assertEqual([], missing, 'ctl event --kind 选项缺 SKILL.md 文档：\n' + '\n'.join(
            f'--kind {kind}：在 .agents/skills/verify-yonty-bot/SKILL.md 补可照抄的用法' for kind in missing))

    def test_ctl_event_kind_doc_catches_new_undocumented_kind(self):
        """反例：临时副本里给 ctl event --kind choices 新增 toast 但 SKILL.md 没写，现算对账要点出 toast。"""
        import tempfile
        src = (ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'ctl').read_text(encoding='utf-8')
        doc = (ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'SKILL.md').read_text(encoding='utf-8')
        altered_src, n = re.subn(r"(add_argument\('--kind',\s*choices=)\[([^\]]*)\]",
                                 lambda m: m.group(1) + '[' + m.group(2) + ", 'toast']", src, count=1)
        self.assertEqual(1, n, 'ctl 的 event --kind choices 写法变了：反例测试要跟上')
        with tempfile.TemporaryDirectory() as d:
            altered = Path(d) / 'ctl'
            altered.write_text(altered_src, encoding='utf-8')
            kinds = ctl_event_kinds(altered)
            self.assertIn('toast', kinds, 'AST 解析要读出新增的 kind')
            self.assertEqual(['toast'], ctl_event_kind_doc_missing(doc, kinds), '新增但 SKILL.md 没写的 kind 要点出 toast')
            self.assertEqual([], ctl_event_kind_doc_missing(doc + '\nctl event --kind toast\n', kinds), '补进 SKILL.md 后放行')



if __name__ == '__main__':
    unittest.main()
