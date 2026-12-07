"""仓库文档：链接、版本号、目录地图对得上，L1 不点名单个测试文件。

Input:  仓库里的文档
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import collections
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT, TEMPLATES  # noqa: E402

TEST_FILE = re.compile(r'(?<![A-Za-z0-9_.])(?:test_[A-Za-z0-9_]+\.py|tests\.test_[A-Za-z0-9_]+)')   # 具体的测试文件：test_x.py 和 tests.test_x 两种写法；通配写法里的 * 和 < 对不上，x.tests.test_a 这种属性写法不算


def named_test_files(text):
    """一份文字里点到的具体测试文件：{名字: [行号]}。"""
    out = collections.defaultdict(list)
    for n, line in enumerate(text.splitlines(), 1):
        for name in TEST_FILE.findall(line): out[name].append(n)
    return dict(out)


class RepoDocsTest(unittest.TestCase):
    def test_linked_files_exist(self):
        for doc in [ROOT / 'README.md', ROOT / 'README.en.md', ROOT / 'AGENTS.md', ROOT / 'app' / 'AGENTS.md', *sorted((ROOT / 'docs').glob('*.md'))]:
            text = doc.read_text(encoding='utf-8')
            for rel in re.findall(r'\]\(([^)#:]+)\)', text):
                self.assertTrue((doc.parent / rel).exists(), f'{doc.name} 链接失效：{rel}')

    def test_agents_md_names_no_test_file(self):
        """L1 不随单个测试文件变（棘轮）：AGENTS.md 不写具体的测试文件（test_x.py、tests.test_x），只写分法和规矩。
        每条并行分支加测试都来改这一行，变基次次冲突；某个测试是干什么的写在它自己的文件头。"""
        self.assertEqual({}, named_test_files('`test_<功能>.py`、`test_acc_*.py`、`test_*_ratchet.py`、latest_x.py、x.tests.test_a 都不是具体文件'))
        self.assertEqual({'test_x.py': [2, 3], 'tests.test_repo_docs': [2]},
                         named_test_files('不列具体文件\n比如 `tests/test_x.py`；只改文档跑 `python3 -m unittest tests.test_repo_docs`\n又提了一次 test_x.py'))
        named = named_test_files((ROOT / 'AGENTS.md').read_text(encoding='utf-8'))
        self.assertFalse(named, 'AGENTS.md 写了具体测试文件：' + '、'.join(
            f'{name}（第 {"、".join(map(str, ns))} 行）' for name, ns in sorted(named.items()))
            + '。L1 只写分法和规矩，加测试不改它：这个测试是干什么的写在它自己的文件头（第一行一句话，再写 Input、Output、Pos）；'
              '要在 AGENTS.md 里指一类测试就用通配写法（`test_acc_*.py`、`test_*_ratchet.py`）。清单不用手写：ls tests/，每个文件头第一行是它测什么。')

    def test_upgrade_wait_metadata_matches_the_hook_change(self):
        """5.0.3 换钩子命令：UPGRADE.json、CHANGELOG 标注、guide 的实现记录三处一致。"""
        self.assertEqual(json.loads((ROOT / 'UPGRADE.json').read_text())['wait_below'], '5.0.3')
        ch = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        sec = ch.split('## [5.0.3]', 1)[1].split('\n## [', 1)[0]
        self.assertIn('**升级会等任务跑完**', sec)
        guide = (ROOT / 'docs' / 'guide.md').read_text(encoding='utf-8')
        line = next(x for x in guide.splitlines() if x.startswith('- 5.0.3'))
        for x in ('wait_below` 是 `5.0.3', 'hook_supervisor.py', '没做护栏自检', '`/bin/sh`、外壳或监管文件本身没了'):
            self.assertIn(x, line)

    def test_every_style_has_label(self):
        styles = sorted(TEMPLATES.glob('rules/style-*.md'))
        self.assertGreaterEqual(len(styles), 4)
        for s in styles:
            self.assertTrue(s.read_text(encoding='utf-8').startswith('<!-- label: '), s.name)

    def test_no_real_ids_in_repo(self):
        pat = re.compile(r'\b(ou|oc|cli)_[0-9a-f]{12,}\b')
        sys.path.insert(0, str(ROOT / 'tests')); from test_accept_static import instance_words
        words = instance_words()   # 主人名字、用户名、设备名、家目录：整个仓库（含 tests）都不能有
        for f in ROOT.rglob('*'):
            if '.git' in f.parts or '_tmp' in f.parts: continue
            if f.is_file() and f.suffix in ('.md', '.py', '.sh', '.json', '.yaml', '.yml', '.mjs'):
                text = f.read_text(encoding='utf-8')
                self.assertIsNone(pat.search(text), f'{f} 含疑似真实 ID')
                for w in words: self.assertNotIn(w, text, f'{f.relative_to(ROOT)} 含实例数据')


if __name__ == '__main__':
    unittest.main()
