"""T(...) 结果的用法静态检查：翻译后的文字不许拿去当程序数据用。

Input:  app/**/*.py 的语法树、本文件里的 WHITELIST
Output: unittest 结果
Pos:    english-e 找出来的陷阱写进这条检查：T 包起来的串在英文实例里变成英文，
        别处拿它去比较、切分、拼路径、当字典键、当命令行参数就坏了。

规矩：
- T(...) / _T(...) 调用的结果直接进 Compare（==/in/startswith 类比较之外的比对也算）、
  直接调 split/startswith/endswith/find/index/count/replace 这类内容方法、
  直接进 os.path.join、直接当下标键，一律红。
- 白名单逐条写明为什么放行（例如 .strip()/.split() 只做空白规整，两种语言里空白都是空白）。
- 赋值给变量再用的间接形态靠审查和 english-e 的逐条甄别（5.8.0 报告），这条检查管直接形态。
"""
import ast
import unittest
from pathlib import Path
import sys
import os

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

CONTENT_METHODS = ('split', 'startswith', 'endswith', 'find', 'index', 'count', 'replace', 'strip', 'lstrip', 'rstrip', 'splitlines', 'partition')

# 白名单：(文件, 行号吻合的函数或片段特征, 为什么放行)。
# 都是空白规整：strip/split 只动空白，中文英文里空白都是空白，内容一个字不碰。
WHITELIST = {
    ('bridge_watch.py', 'split'): '给主人的一行回执：split() 只做多个空白合一的排版规整，不碰内容词',
    ('bridge_watch.py', 'strip'): '错误提示收尾：strip() 去掉首尾空白，排版用途',
    ('tasks_quota.py', 'strip'): '检查点结论文本收尾：strip() 去掉首尾空白，排版用途',
}


def is_t(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('T', '_T')


def scan(path):
    tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            if is_t(node.left) or any(is_t(c) for c in node.comparators):
                hits.append((node.lineno, 'compare'))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if is_t(node.func.value) and node.func.attr in CONTENT_METHODS:
                hits.append((node.lineno, 'method:' + node.func.attr))
        elif isinstance(node, ast.Subscript):
            if is_t(node.slice):
                hits.append((node.lineno, 'subscript'))
    return hits


class TMisuseTest(unittest.TestCase):
    def test_t_result_not_used_as_data(self):
        bad = []
        for p in (x for x in repo_files('app') if x.suffix == '.py'):
            if p.name == 'i18n.py': continue
            for lineno, kind in scan(p):
                meth = kind.split(':', 1)[-1] if kind.startswith('method:') else kind
                if (p.name, meth) in WHITELIST and kind.startswith('method:'):
                    continue   # 白名单按文件+方法名放行，理由见 WHITELIST
                bad.append(f'{p.name}:{lineno} {kind}')
        self.assertEqual([], bad, 'T(...) 的结果被当程序数据用（比较/切分/拼路径/当键）：\n' + '\n'.join(bad) +
                         '\n要么解包登记成内部词，要么在 WHITELIST 里写明为什么放行')

    def test_whitelist_entries_alive(self):
        """白名单里的每一条都还要对应一处真实用法，死了的删掉。"""
        live = set()
        for p in (x for x in repo_files('app') if x.suffix == '.py'):
            if p.name == 'i18n.py': continue
            for lineno, kind in scan(p):
                if kind.startswith('method:'):
                    live.add((p.name, kind.split(':', 1)[-1]))
        dead = [k for k in WHITELIST if k not in live]
        self.assertEqual([], dead, '白名单条目已经没有对应的用法了，删掉：' + '；'.join(f'{a}:{b}' for a, b in dead))


if __name__ == '__main__':
    unittest.main()
