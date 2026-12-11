"""防回退：app/、scripts/ 的现行文件不再出现内置软件工厂及其上游项目的名字。

Input:  git index 里 app/ 和 scripts/ 的文件内容
Output: unittest 结果
Pos:    tests/ 下的静态棘轮，不是行为测试；本检查自己是允许出现这些名字的例外
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402

TERMS = re.compile(r"software-factory|软件工厂|工厂模式|pstack|poteto", re.I)


class FactoryTermsTest(unittest.TestCase):
    def test_app_and_scripts_do_not_name_factory_pack_or_upstream(self):
        hits = []
        for p in TB.repo_files(("app", "scripts")):
            if not p.is_file(): continue
            text = p.read_bytes().decode("utf-8", "ignore")
            for n, line in enumerate(text.splitlines(), 1):
                if TERMS.search(line): hits.append(f"{p.relative_to(TB.ROOT).as_posix()}:{n}")
        self.assertEqual([], hits, "app/、scripts/ 的现行文件里又出现被拆出的工厂或上游名字：" + "、".join(hits))


if __name__ == "__main__":
    unittest.main()
