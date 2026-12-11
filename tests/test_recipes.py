"""个人场景菜谱的防腐测试：六页都在、每页不超过 60 行且有中英两段；菜谱里抽出的 tasks.py 命令逐条过操作表；旧模板那一整套删干净。

Input:  app/docs-agent/recipes/*.md、app/ops.py、app/i18n.py
Output: unittest 结果
Pos:    tests/ 下的静态行为测试；不建实例、不跑智能体
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recipe_commands as RC  # noqa: E402
from bases import repo_files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT / 'app' / 'docs-agent' / 'recipes'
EXPECTED = ['cloudflare-watch.md', 'default-division.md', 'gmail-summary.md', 'mail-alert.md', 'pr-summary.md', 'x-watch.md']


def ops_module():
    spec = importlib.util.spec_from_file_location('yb_ops_recipes_test', ROOT / 'app' / 'ops.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def request_of(ops, cmd):
    """把命令行参数折成操作表 req；只认 --键 值 和布尔旗标。返回 (req, 错误)。"""
    if not cmd.argv: return {}, '空命令'
    op = cmd.argv[0]
    if op not in ops.OPS: return {}, f'操作表没有 {op}'
    spec = ops.OPS[op]['args']
    req, i = {}, 1
    while i < len(cmd.argv):
        tok = cmd.argv[i]
        if not tok.startswith('--') or tok == '--': return {}, f'{op} 有不是参数的 token：{tok}'
        key = tok[2:]
        if key not in spec: return {}, f'{op} 没有参数 --{key}'
        if spec[key].get("flag"):
            req[key] = True; i += 1
            continue
        if i + 1 >= len(cmd.argv): return {}, f'{op} 的 --{key} 缺值'
        req[key] = cmd.argv[i + 1]; i += 2
    return req, ''


class RecipesTest(unittest.TestCase):
    def test_every_recipe_exists_is_short_bilingual_and_has_commands(self):
        self.assertEqual(sorted(p.name for p in RECIPES.glob('*.md')), EXPECTED)
        for p in RECIPES.glob('*.md'):
            with self.subTest(recipe=p.name):
                lines = p.read_text(encoding='utf-8').splitlines()
                self.assertLessEqual(len(lines), 60, '一页菜谱不超过 60 行')
                self.assertIn('## 中文', lines)
                self.assertIn('## English', lines)
                cmds = RC.commands_in(p)
                self.assertTrue([c for c in cmds if c.tag.startswith('bash-setup')], '要有搭建命令')
                self.assertTrue([c for c in cmds if c.tag == 'bash-cleanup'], '要有收掉命令')

    def test_extracted_commands_validate_against_the_operation_table(self):
        ops = ops_module()
        bad = []
        for p in sorted(RECIPES.glob('*.md')):
            try: cmds = RC.commands_in(p)
            except ValueError as e:
                bad.append(f'{p.name}: {e}'); continue
            for c in cmds:
                req, err = request_of(ops, c)
                if not err: err = ops.check(c.argv[0], req)
                if err: bad.append(f'{p.name}: {c.line}: {err}')
        self.assertEqual(bad, [])

    def test_old_pack_tooling_is_gone(self):
        """个人场景改走菜谱以后，旧模板那一整套要删干净：文件不在、操作表和 i18n 里没有 pack、源码和文档不再提 yonty.pack 和 tasks.py pack。"""
        for rel in ('app/pack.py', 'app/packs', 'docs/packs.md', 'app/docs-agent/模式包.md', 'tests/test_pack.py', 'tests/test_acc_pack.py'):
            self.assertFalse((ROOT / rel).exists(), f'{rel} 还在')
        ops = ops_module()
        self.assertNotIn('pack', ops.OPS, '操作表里还有 pack')
        self.assertNotIn('pack', ops.NOW, '当场办的操作里还有 pack')
        spec = importlib.util.spec_from_file_location('yb_i18n_recipes_test', ROOT / 'app' / 'i18n.py')
        i18n = importlib.util.module_from_spec(spec); spec.loader.exec_module(i18n)
        left = [k for k in i18n.TEXT if k == 'pack' or k.startswith('pack.') or k.startswith('ops.pack.')]
        self.assertEqual(left, [], 'i18n 里还有 pack 的文案')
        self.assertTrue('pack_literal' not in i18n.PROTOCOL_ALIASES, '协议词表里还有包词表')
        hits = []
        for p in repo_files(['app', 'scripts', 'docs']):
            if p.is_file() and p.suffix in ('.py', '.md', '.json', '.sh', '.txt', '.yml', '.mjs') and 'archive' not in p.parts:
                text = p.read_text(encoding='utf-8', errors='replace')
                hits += [f'{p.relative_to(ROOT)}: {w}' for w in ('yonty.pack', 'tasks.py pack') if w in text]
        self.assertEqual(hits, [], '源码和文档里还提旧模板')

    def test_docs_index_points_control_at_recipes(self):
        overview = (ROOT / 'app' / 'docs-agent' / '总览.md').read_text(encoding='utf-8')
        self.assertIn('recipes/gmail-summary', overview)
        self.assertIn('菜谱', overview)


if __name__ == '__main__': unittest.main()
