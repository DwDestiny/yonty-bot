"""P2 去私有的盲验收测试：只按 contract.md §5 的 MR-B1 第 1–4 条、MR-B2 第 1–2 条写，不看实现。

Input:  MR-B1 第 1、2 条：仓库复制到临时目录，向导从副本里跑 scripts/setup.py --answers <JSON 文件>（夹具借 test_acc_setup_wizard.SetupWizard：
        只借它的干净副本、假程序和假 IM 校验，不继承它的用例）；
        MR-B1 第 3 条和 MR-B2 两条：仓库里 git 管的文件（经 bases.repo_files，不从仓库根遍历文件系统）；
        MR-B1 第 4 条：test_accept_flow.Inst 的临时实例，直接调实例里的 hooks/private_guard.py
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网，不跑真的智能体，答案里的 ID、密钥都是夹具拼的。
        私有物的名字在本文件里一律拼接写：在仓库里搜这些名字不会命中本文件。
        MR-B2 第 3 条（文字改动不改运行时行为、主线测试不改全过）由 CI 跑全量覆盖，本文件不重复

对接口的假设（约定没给死的，取最自然的写法；实现方向不同要改这里，经主幕僚转告）：
1. MR-B1 第 2 条“用户自己的答案里显式给了目录”：答案 JSON 里用跟 config.json 同名的键——add_dirs（字符串列表）、
   search_roots（对象列表，形状同 config.json 的 private.search_roots：root 必填，exclude 可选）。两个键都不给就是新实例的缺省。
2. 答案里带 ~ 的目录，写进 config.json 时展开成绝对路径或原样保留都算写对：按向导看到的家目录展开后再比。
3. MR-B2 第 1 条扫 app/、docs/、scripts/（模板、模式包都在 app/ 下），不含 tests/；名字按约定里的写法区分大小写。
4. MR-B2 第 2 条“最多一处历史说明”：主幕僚裁定“一处”指历史说明这一类位置，即 CHANGELOG.md 和 docs/archive/ 下的文件，里面出现几次都行；
   其他任何文件（AGENTS.md、README、代码、模板这些，不含 tests/）出现一次就是红。
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402
import test_acc_setup_wizard as W  # noqa: E402

AUTHOR_DIRS = ('~/wi' + 'ki', '~/notes' + '/kb', '~/pers' + 'onal')        # MR-B1 第 1 条：样例里不该再有的三个
AUTHOR_DOC, NEUTRAL_DOC = '作者' + '的目录', '示例' + '目录'                 # MR-B1 第 3 条：文档里的说法
INTERNAL_NAMES = ('term' + 'via', 'Vibe' + 'Manager') + tuple(n + '-rules' for n in ('testing', 'development', 'ci', 'dispatch', 'usage', 'expression'))   # MR-B2 第 1 条
OLD_SKILL = 'feishu-claude' + '-bot'                                         # MR-B2 第 2 条：前身 skill
USER_NOTES = '~/no' + 'tes'                                                  # 用户自己显式给的目录（约定里的中性示例，不是私有物）
USER_EXCLUDES = tuple('**/' + w + '/**' for w in ('peo' + 'ple', 'dai' + 'ly', 'dra' + 'fts'))   # 用户自己写的排除项


def canon(home, path):
    """"~" 按向导看到的家目录展开后再比（见假设 2）。"""
    return os.path.normpath(home + path[1:] if path.startswith('~') else path)


def repo_blob(*scopes):
    """仓库里 git 管的文件：(相对路径, 字节内容)。scopes 是 pathspec（'app' 这种目录前缀），不给就是全仓库。"""
    for p in TB.repo_files(scopes or None):
        if p.is_file(): yield p.relative_to(TB.ROOT).as_posix(), p.read_bytes()


class SampleConfigTest(unittest.TestCase):
    """MR-B1 第 1、2 条：样例配置和新实例里没有作者自己的目录。"""

    @classmethod
    def setUpClass(cls):
        W.SetupWizard.setUpClass()
        cls.addClassCleanup(W.SetupWizard.tearDownClass)

    def setUp(self):
        self.w = W.SetupWizard()   # 不带用例名实例化：只要它的 setUp 建出来的夹具
        self.w.setUp()
        self.addCleanup(self.w.doCleanups)

    def generate(self, **over):
        """非交互跑一遍向导（--answers 给一个 JSON 文件），返回生成的 config.json。"""
        r = self.w.run_answers(self.w.answers(**over))
        self.assertEqual(r.rc, 0, r.text[-3000:])
        return json.loads((self.w.base / 'inst' / 'bot' / 'config.json').read_text(encoding='utf-8'))

    def test_1_sample_config_has_no_author_dirs(self):
        example = (TB.ROOT / 'app' / 'config.example.json').read_text(encoding='utf-8')
        left = [n for n in AUTHOR_DIRS if n in example]
        self.assertEqual(left, [], '样例配置里还有作者自己的目录：' + repr(left))

    def test_1_instance_from_non_interactive_setup_has_no_author_dirs(self):
        text = json.dumps(self.generate(), ensure_ascii=False)
        left = [n for n in AUTHOR_DIRS if n in text]
        self.assertEqual(left, [], '非交互向导生成的新实例里还有作者自己的目录：' + repr(left))

    def test_2_new_instance_has_empty_add_dirs_and_search_roots(self):
        cfg = self.generate()
        self.assertEqual(cfg.get('add_dirs'), [])
        self.assertEqual(cfg.get('private', {}).get('search_roots'), [])

    def test_2_directories_are_written_when_answers_give_them(self):
        root = {'root': USER_NOTES, 'exclude': list(USER_EXCLUDES)}
        cfg = self.generate(add_dirs=[USER_NOTES], search_roots=[root])
        home = str(self.w.base / 'home')
        self.assertEqual([canon(home, d) for d in cfg.get('add_dirs') or []], [canon(home, USER_NOTES)])
        roots = cfg.get('private', {}).get('search_roots')
        self.assertIsInstance(roots, list, roots)
        self.assertEqual([(canon(home, r['root']), list(r.get('exclude', []))) for r in roots], [(canon(home, USER_NOTES), list(USER_EXCLUDES))])


class DocsTest(unittest.TestCase):
    """MR-B1 第 3 条：文档不再把样例目录说成作者的目录。"""

    def test_3_docs_call_sample_dirs_example_dirs(self):
        for rel in ('docs/guide.md', 'docs/troubleshooting.md'):
            with self.subTest(doc=rel):
                text = (TB.ROOT / rel).read_text(encoding='utf-8')
                lines = [l.strip()[:160] for l in text.splitlines() if AUTHOR_DOC in l]
                self.assertEqual(lines, [], f'{rel} 还把样例目录说成作者的目录：{lines}')   # 只报命中的行，不把整份文档打出来
                self.assertTrue(NEUTRAL_DOC in text, f'{rel} 没有把样例目录叫“{NEUTRAL_DOC}”')


class PrivateGuardSearchRootsTest(TB.ProductThreadsCase):
    """MR-B1 第 4 条：private_guard 对空 search_roots 和显式配置的 search_roots 各按原规则办。"""

    def make(self, search_roots):
        def patch(cfg): cfg['private']['search_roots'] = search_roots
        self.e = A.Inst(self, cfg_patch=patch)

    def hook(self, tool, ti):
        return self.e.hook('private_guard.py', tool, ti, FCB_PRIVATE='0')

    def rewritten(self, cmd):
        """Bash 命令过一遍钩子：返回改写后的命令；没被改写就原样返回。"""
        r = self.hook('Bash', {'command': cmd})
        self.assertEqual(r.returncode, 0, cmd + '\n' + r.stdout + r.stderr)
        out = [l for l in r.stdout.splitlines() if l.strip()]
        return json.loads(out[-1])['hookSpecificOutput']['updatedInput']['command'] if out else cmd

    def blocked(self, tool, ti, word):
        r = self.hook(tool, ti)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn('Traceback', r.stderr)   # 是护栏按规则拦的，不是钩子自己没跑成
        self.assertIn(word, r.stderr)

    def passes(self, tool, ti):
        r = self.hook(tool, ti)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), '', '没改写就不该有输出')

    def test_4_empty_search_roots_is_no_whole_dir_search(self):
        self.make([])
        find, grep, glob = (('Bash', {'command': f'find {USER_NOTES} -name x'}), ('Grep', {'pattern': 'x', 'path': USER_NOTES}),
                            ('Glob', {'pattern': '**/*.md', 'path': USER_NOTES}))
        for tool, ti in (find, grep, glob):
            with self.subTest(tool=tool, ti=ti): self.passes(tool, ti)
        cmd = f'rg -l foo {USER_NOTES}'
        self.assertEqual(self.rewritten(cmd), cmd, '没有全库搜索目录时不改写命令')
        self.blocked('Bash', {'command': f'cat {self.e.work}/secret/a.md'}, '私密资料只在主人私聊里能碰')   # 私密路径照拦

    def test_4_explicit_search_root_keeps_users_own_excludes(self):
        self.make([{'root': USER_NOTES, 'exclude': list(USER_EXCLUDES)}])
        cmd = self.rewritten(f'rg -l foo {USER_NOTES}')
        for g in USER_EXCLUDES: self.assertIn("--glob '!" + g + "'", cmd)
        cmd = self.rewritten(f'grep -rl foo {USER_NOTES}/')
        for g in USER_EXCLUDES: self.assertIn('--exclude-dir=' + g.split('/')[-2], cmd)
        self.blocked('Bash', {'command': f'find {USER_NOTES} -name x'}, 'rg 或 grep')
        self.blocked('Grep', {'pattern': 'x', 'path': USER_NOTES}, 'rg')
        self.passes('Grep', {'pattern': 'x', 'path': USER_NOTES + '/concepts'})   # 指定子目录可以
        other = f'rg -l foo {self.e.work}/proj'                                 # 别的目录不受这个目录的排除项影响
        self.assertEqual(self.rewritten(other), other)


class RepoTextTest(unittest.TestCase):
    """MR-B2 第 1、2 条：仓库正文里没有内部名，前身 skill 最多留一处历史说明。"""

    def test_1_internal_names_are_gone_from_app_docs_scripts_templates_and_packs(self):
        hits = [(rel, n) for rel, data in repo_blob('app', 'docs', 'scripts') for n in INTERNAL_NAMES if n.encode() in data]
        self.assertEqual(hits, [], f'仓库正文里还有内部名，共 {len(hits)} 处：' + ', '.join(f'{r}→{n}' for r, n in hits))

    def test_2_predecessor_skill_only_in_one_historical_note_and_never_in_code_or_rules(self):
        old = OLD_SKILL.encode()
        everywhere = [(rel, data.count(old)) for rel, data in repo_blob() if not rel.startswith('tests/') and old in data]
        stray = [(rel, n) for rel, n in everywhere if rel != 'CHANGELOG.md' and not rel.startswith('docs/archive/')]   # “一处”指历史说明这一类位置，里面出现几次都行
        self.assertEqual(stray, [], '前身 skill 只许留在历史说明（CHANGELOG.md、docs/archive/）里，别的文件出现一次就是红：' + ', '.join(f'{r}×{n}' for r, n in stray))


if __name__ == '__main__':
    unittest.main()
