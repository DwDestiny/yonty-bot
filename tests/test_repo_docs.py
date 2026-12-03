"""仓库文档：链接、版本号、目录地图对得上。

Input:  仓库里的文档
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT, TEMPLATES  # noqa: E402


class RepoDocsTest(unittest.TestCase):
    def test_linked_files_exist(self):
        for doc in [ROOT / 'README.md', ROOT / 'README.en.md', ROOT / 'AGENTS.md', *sorted((ROOT / 'docs').glob('*.md'))]:
            text = doc.read_text(encoding='utf-8')
            for rel in re.findall(r'\]\(([^)#:]+)\)', text):
                self.assertTrue((doc.parent / rel).exists(), f'{doc.name} 链接失效：{rel}')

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
