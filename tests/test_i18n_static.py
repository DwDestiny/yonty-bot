"""中文字面量的静态闸门：给人看的串必须包在 T(...) 里；裸的裸串为 0。

Input:  app/**/*.py、tests/i18n_registry.json（内部词和日志词的登记）、tests/i18n_en_missing.json（en.json 缺口条数基线）
Output: unittest 结果；--update 重写 en.json 缺口基线
Pos:    i18n 机器改写后的 ratchet。AST 只数字符串字面量：docstring 不算，注释不在 AST 里；app/i18n.py 自己不算；
        名字叫 *_ALIASES 的明确别名表不算；T(...) 第一个参数是词表键，不算裸串。

规矩：
- 裸中文字面量（不在 T 里、字面值不在内部词登记、不在日志登记里）为 0，一个都不行。
- en.json 缺的条数只许减：翻译推进一格就 --update 一次。

用法：
    python3 -m unittest tests.test_i18n_static   # 正常检查
    python3 tests/test_i18n_static.py --update   # en.json 缺口确实减少后更新基线并一起提交
"""
import ast
import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'tests' / 'i18n_registry.json'
EN_MISSING = ROOT / 'tests' / 'i18n_en_missing.json'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402
CJK = re.compile(r'[㐀-䶿一-鿿豈-﫿]')
ALIAS_TABLE = re.compile(r'^(?:[A-Z0-9]+_)*(?:LEGACY|PROTOCOL|TOKEN)_ALIASES$')


def _docstring_constants(tree):
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, 'body', None)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def _target_names(node):
    if isinstance(node, ast.Name): yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for x in node.elts: yield from _target_names(x)
    elif isinstance(node, ast.Starred): yield from _target_names(node.value)


def _alias_table_constants(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign): targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign): targets, value = [node.target], node.value
        else: continue
        if value is not None and any(ALIAS_TABLE.fullmatch(name) for t in targets for name in _target_names(t)):
            out.update(id(x) for x in ast.walk(value) if isinstance(x, ast.Constant))
    return out


def _t_key_constants(tree):
    """T(...) 第一个参数位置里的字符串常量 id：它们是词表键，不算裸串。"""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('T', '_T') and node.args:
            out.update(id(x) for x in ast.walk(node.args[0]) if isinstance(x, ast.Constant))
    return out


def count_source(text, filename='<memory>'):
    """一份源码里非 docstring 的中文字符串字面量片数（含 T 里的；只是计数工具，给扫描器和自证用）。"""
    tree = ast.parse(text, filename=filename)
    skip = _docstring_constants(tree) | _alias_table_constants(tree)
    return sum(1 for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip and CJK.search(node.value))


def zh_literals(path):
    """一个文件里所有中文串常量（排除 docstring 和别名表），带是否在 T 键位置。"""
    text = path.read_text(encoding='utf-8')
    tree = ast.parse(text, str(path))
    skip = _docstring_constants(tree) | _alias_table_constants(tree)
    in_t = _t_key_constants(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip and CJK.search(node.value):
            out.append((node.value, id(node) in in_t))
    return out


def load_registry():
    if not REGISTRY.exists(): return {'internal': [], 'log': []}
    with open(REGISTRY, encoding='utf-8') as f: rows = json.load(f)
    if not isinstance(rows, dict) or not all(isinstance(rows.get(k), list) for k in ('internal', 'log')):
        raise ValueError(f'{REGISTRY} 要写成 {{"internal": [...], "log": [...]}}')
    return rows


def scan_bare():
    """裸中文字面量：不在 T 键位置、字面值不在内部词/日志登记。返回 {文件: [字面值]}。app/i18n.py 是词表本身，不算。"""
    reg = load_registry()
    exempt_words = set(reg['internal']) | set(reg['log'])
    rows = {}
    for p in (x for x in repo_files('app') if x.suffix == '.py'):
        rel = p.relative_to(ROOT).as_posix()
        if rel == 'app/i18n.py': continue
        bad = sorted({v for v, in_t in zh_literals(p) if not in_t and v not in exempt_words})
        if bad: rows[rel] = bad
    return rows


def scan_logs_unregistered():
    """日志登记只许减：登记了但全仓已经没有的词要红（逼人删），没登记的日志词不算裸串但也不算错——登记是给真正没法包的位置。"""
    reg = load_registry()
    live = set()
    for p in (x for x in repo_files('app') if x.suffix == '.py'):
        if p.name == 'i18n.py': continue
        for v, _ in zh_literals(p): live.add(v)
    return [w for w in reg['internal'] + reg['log'] if w not in live and not any(w in x for x in live)]


def t_keys():
    """全仓 T(...) 第一个参数的中文键（静态能定出来的）。"""
    keys = set()
    for p in (x for x in repo_files('app') if x.suffix == '.py'):
        if p.name == 'i18n.py': continue
        tree = ast.parse(p.read_text(encoding='utf-8'), str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('T', '_T') and node.args:
                a = node.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str): keys.add(a.value)
    return keys


def en_table():
    p = ROOT / 'app' / 'texts' / 'en.json'
    if not p.exists(): return {}
    with open(p, encoding='utf-8') as f: return json.load(f)


def en_missing_count():
    keys = t_keys()
    en = en_table()
    return sum(1 for k in keys if k not in en)


def load_en_missing_baseline():
    if not EN_MISSING.exists(): return None
    with open(EN_MISSING, encoding='utf-8') as f: rows = json.load(f)
    return rows.get('missing')


FULLWIDTH_WRAP = re.compile(r"""(?:f["']（|[+][ ]*["']（|["']（[^"'\n]*["'][ ]*[+])""")   # f串全角开括号起头、或全角开括号和别的串直接拼


def scan_fullwidth_wraps():
    """写死的全角括号拼进串里（f"（{x}）"、'（' + x + '）' 这类）：给人看的话要按实例语言走 i18n
    （fmt.paren / fmt.paren_dot 词表键或 T('（') 片段），写死全角英文实例就漏馅。零容忍，和裸中文一样不许登记。
    T(/tr( 参数位里的不算（那是词表键本身）。"""
    hits = []
    for p in (x for x in repo_files('app') if x.suffix == '.py'):
        if p.name == 'i18n.py': continue
        rel = p.relative_to(ROOT).as_posix()
        for n, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
            if line.strip().startswith('#'): continue
            for m in FULLWIDTH_WRAP.finditer(line):
                frag = line[max(0, m.start() - 8):m.start()]
                if re.search(r'(?:^|\W)(?:T|tr|_T)\(\s*$', frag): continue   # T('（') 这类词表键位置
                hits.append(f"{rel}:{n}")
                break
    return hits


class StaticBaselineTest(unittest.TestCase):
    def test_no_bare_chinese_literals(self):
        rows = scan_bare()
        if not rows: return
        lines = ['有裸的中文字面量（不在 T 里、没登记）：']
        for path, vals in sorted(rows.items()):
            lines.append(f'  - {path}: {len(vals)} 种，例如 {vals[0][:40]}')
        lines += ['', '怎么办：',
                  '  1. 给人看、给智能体看的串包进 T("…")（scripts/ci/i18n_wrap.py 机器跑）；',
                  '  2. 内部比对词、解析词登记进 tests/i18n_registry.json 的 internal；日志进 log；登记只许减。',
                  '  3. 拿不准的一律当内部词登记，别当文案包。']
        self.fail('\n'.join(lines))

    def test_registry_has_no_dead_entries(self):
        dead = scan_logs_unregistered()
        self.assertEqual([], dead, '登记表里有全仓已经找不到的词，删掉：' + '；'.join(w[:30] for w in dead[:5]))

    def test_no_hardcoded_fullwidth_wraps(self):
        hits = scan_fullwidth_wraps()
        self.assertEqual(hits, [], "写死的全角括号拼接（给人看的话要走 fmt.paren / fmt.paren_dot / T('（') 片段）：\n" + "\n".join(hits))

    def test_english_tables_have_no_parenthetical_s_plurals(self):
        """英文词表不许再写 task(s) 这种括号偷懒：i18n.py 的 TEXT、texts/ 行式词表和 en.json 平表都查。"""
        bad = []
        tree = ast.parse((ROOT / 'app' / 'i18n.py').read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'TEXT' for t in node.targets):
                for key, row in ast.literal_eval(node.value).items():
                    if '(s)' in row.get('en', ''): bad.append(key)
                break
        for p in repo_files('app/texts'):
            if p.suffix != '.json': continue
            rows = json.loads(p.read_text(encoding='utf-8'))
            if p.name == 'en.json': bad += [k for k, v in rows.items() if '(s)' in v]
            else: bad += [k for k, row in rows.items() if '(s)' in row.get('en', '')]
        self.assertEqual([], bad)

    RECEIPTS = ('服务没在跑，没收下。', '都是最新。', '定时任务没建：权限范围超出了创建者能给的。', '定时任务没改：{0}。', '定时任务没改：没有 {0}。/schedules 看全部。',
                '没有定时任务 {0}。/schedules 看全部。', '给 {0} 的指令是空的，没转。', '{0} 的常驻提示词删了。', '分支 {0} 不是 bot/ 开头，没推。',
                '还没查过更新，发 /updates check 现在查。', '已经有一个在装，等它装完。', '后台进程没了（机器重启或被杀）')

    def test_translations_do_not_turn_newlines_into_literal_backslash_n(self):
        """译文里的换行要是真换行：写成反斜杠加 n，回执里的命令和说明会粘成一行，照抄跑不了。原文自己就写着反斜杠 n 的不算。"""
        def walk(o):
            for k, v in o.items():
                if isinstance(v, dict): yield from walk(v)
                elif isinstance(v, str) and '\\n' in v and '\\n' not in k: yield k[:60]
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app', 'texts', 'en.json'), encoding='utf-8') as f: table = json.load(f)
        self.assertEqual(list(walk(table)), [])

    def test_english_receipts_start_with_a_capital(self):
        """英文实例里整句回执句首大写：命令行和斜杠命令直接回给人的那几句不许小写开头（en.json 平表、i18n.py 内置 TEXT 和 texts/ 行式词表一起查点名的几条）。"""
        en = en_table()
        low = [f'{k} -> {en.get(k)}' for k in self.RECEIPTS if re.match(r'^[a-z]', en.get(k, 'X'))]
        rows = {}
        for node in ast.parse((ROOT / 'app' / 'i18n.py').read_text(encoding='utf-8')).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'TEXT' for t in node.targets):
                rows.update(ast.literal_eval(node.value))
                break
        for p in repo_files('app/texts'):
            if p.suffix != '.json' or p.name == 'en.json': continue
            rows.update(json.loads(p.read_text(encoding='utf-8')))
        missing = [k for k in self.KEYED if k not in rows]
        self.assertEqual([], missing, '英文回执登记键在词表里找不到：' + '；'.join(missing))
        low += [f'{k} -> {rows[k]}' for k in self.KEYED if k in rows and re.match(r'^[a-z]', str(rows[k].get('en', 'X')))]
        self.assertEqual([], low, '英文回执句首要大写：' + '；'.join(low))

    KEYED = ('tasks.no_such_task', 'quota.switch_next', 'gateway.unavailable.files', 'decide.mean.off', 'decide.mean.on.ambient', 'decide.mean.on.task', 'decide.mean.shadow.ambient', 'decide.mean.shadow.task')   # scope.read_boundary 是接在前缀后面的后半句，不算句首

    def test_perms_first_line_has_no_trailing_space_in_english(self):
        """/perms 首行“等你定的权限请求：”后面是换行的条目：英文不留行尾空格。"""
        head = en_table().get('等你定的权限请求：')
        self.assertTrue(head, 'en.json 缺 /perms 首行')
        self.assertEqual(head, head.rstrip())

    def test_en_missing_only_shrinks(self):
        base = load_en_missing_baseline()
        if base is None: self.skipTest('还没有 en 缺口基线')
        now = en_missing_count()
        self.assertLessEqual(now, base, f'en.json 缺口变多了：{base} -> {now}；翻译后跑 --update 更新基线')


class ScannerSelfTest(unittest.TestCase):
    def test_scanner_excludes_docstrings_comments_and_alias_tables(self):
        src = '''"""模块 docstring 中文。"""
# 注释里的中文不在 AST 里
LEGACY_ALIASES = {"遗留": "中文"}
TEAM_LEGACY_ALIASES = {"旧词": "中文"}

def f():
    """函数 docstring 中文。"""
    x = "正文中文"
    return x
'''
        self.assertEqual(count_source(src), 1)

    def test_scanner_counts_fstring_chinese_pieces(self):
        self.assertEqual(count_source('x = f"前缀{name}中文"\n'), 2)

    def test_t_key_not_bare(self):
        with tempfile_copy('X = T("中文键")\n') as p:
            rows = zh_literals(p)
            self.assertEqual([( '中文键', True)], rows)


import tempfile

def tempfile_copy(src):
    class P:
        def __init__(self, text):
            self.f = tempfile.NamedTemporaryFile('w', suffix='.py', delete=False, encoding='utf-8')
            self.f.write(text); self.f.close()
        def read_text(self, encoding='utf-8'): return open(self.f.name, encoding=encoding).read()
        def __enter__(self): return self
        def __exit__(self, *a): os.unlink(self.f.name)
        def __str__(self): return self.f.name
    return P(src)


def update_baseline():
    n = en_missing_count()
    EN_MISSING.write_text(json.dumps({'missing': n}, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'已更新 {EN_MISSING}：en.json 缺口 {n} 条')


if __name__ == '__main__':
    if sys.argv[1:] == ['--update']:
        update_baseline()
    else:
        unittest.main()
