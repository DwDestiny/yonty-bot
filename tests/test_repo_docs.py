"""仓库文档：链接、版本号、目录地图对得上，L1 不点名单个测试文件，也不点名 app/ 下的模块文件，AGENTS.md 单个不超过 8KB，仓库里没有真实 ID。

Input:  仓库里的文档、每份 AGENTS.md 的字节数、仓库文件里有没有真实 ID 和实例数据；app/ 下的文件名
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import collections
import html
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT, TEMPLATES, repo_files as git_repo_files  # noqa: E402

REAL_ROOT = ROOT   # 结构自测会临时改本模块的 ROOT；真仓库根按导入时认准

ESCAPED = re.compile(r'\\([!-/:-@\[-`{-~])')   # Markdown 的反斜杠转义：反斜杠加一个 ASCII 标点，读出来是那个标点
STEM = r'test_[A-Za-z0-9_]*[A-Za-z0-9]'       # 具体的测试模块名，以字母或数字收尾：test_acc_*、test_acc_ 这样的通配和前缀不算
TEST_FILE = re.compile(r'(?<![A-Za-z0-9_.])(?:tests\.' + STEM + '|' + STEM + r'\.py|' + STEM + ')(?![A-Za-z0-9_])')   # test_x.py、tests.test_x、不带后缀的 test_x 三种写法；前面紧挨着字母、数字、下划线或点的（_test_x.py、latest_x.py、x.tests.test_a）是别的名字
MODULE_FILE = re.compile(r'(?<![A-Za-z0-9_-])[A-Za-z0-9_-]+\.(?:py|mjs|sh)(?![A-Za-z0-9_])')   # 带后缀的文件名，只要名字：app/bridge.py、hooks/agy_hook.sh 认出 bridge.py、agy_hook.sh
APP_CODE = ('.py', '.mjs', '.sh')


def plain(line):
    """扫描前先归一 Markdown 的写法：去掉反斜杠转义、解 HTML 实体，套了几层就解几层。test\\_direct.py、test&#95;direct.py 读出来都是 test_direct.py。"""
    for _ in range(5):
        new = html.unescape(ESCAPED.sub(r'\1', line))
        if new == line: return new
        line = new
    return line


def named(text, pattern):
    """一份文字里按 pattern 认出的名字：{名字: [行号]}。一行一行归一，行号还是原文的。"""
    out = collections.defaultdict(list)
    for n, line in enumerate(text.splitlines(), 1):
        for name in pattern.findall(plain(line)): out[name].append(n)
    return dict(out)


def named_test_files(text):
    """一份文字里点到的具体测试文件：{名字: [行号]}。"""
    return named(text, TEST_FILE)


def app_module_files(root):
    """app/ 下的模块文件名（.py、.mjs、.sh，各层目录都算），只要名字。真仓库只取 git 管的文件；root 是合成夹具时才按目录遍历。"""
    files = git_repo_files('app') if root == REAL_ROOT else sorted((root / 'app').rglob('*'))
    return {p.name for p in files if p.is_file() and p.name.endswith(APP_CODE)}


def named_app_modules(text, names):
    """一份文字里点到的 app/ 模块文件：{文件名: [行号]}。只认 names 里有的，scripts/ 下的脚本不在此列。"""
    return {k: v for k, v in named(text, MODULE_FILE).items() if k in names}


L2_MAX = 8192   # AGENTS.md 单个文件的上限（8KB）：只写目录职责和成员清单，不按任务累积说明
SKIPPED_DIRS = ('.git', '_tmp')   # 扫仓库时不进去的目录：按相对仓库根的目录名认
SCAN_SUFFIXES = ('.md', '.py', '.sh', '.json', '.yaml', '.yml', '.mjs')
REAL_ID = re.compile(r'\b(ou|oc|cli)_[0-9a-f]{12,}\b')   # 飞书的用户、群、应用 ID 的样子


def repo_files(root):
    """要扫的仓库文件。真仓库只取 git 管的文件（bases.repo_files）；root 是合成夹具时才按目录遍历，
    不进去的目录（SKIPPED_DIRS）按相对仓库根的目录名认，不按绝对路径：合成夹具也常放在名叫 _tmp 的目录下。"""
    if root == REAL_ROOT:
        yield from git_repo_files()
        return
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIPPED_DIRS)
        for name in sorted(files): yield Path(d) / name


def agents_md_sizes(root):
    """仓库里每份 AGENTS.md 的字节数：{相对路径: 字节}。各层目录都算；不进去的目录见 repo_files。"""
    return {f.relative_to(root).as_posix(): f.stat().st_size for f in repo_files(root) if f.name == 'AGENTS.md'}


def repo_file_hits(root, words):
    """仓库里像真实 ID 或含实例数据的文件：[(相对路径, 说明)]。words 是实例数据的样子：主人名字、用户名、设备名、家目录。"""
    hits = []
    for f in repo_files(root):
        if f.suffix not in SCAN_SUFFIXES: continue
        text = f.read_text(encoding='utf-8'); rel = f.relative_to(root).as_posix()
        if REAL_ID.search(text): hits.append((rel, '含疑似真实 ID'))
        hits += [(rel, '含实例数据') for w in words if w in text]
    return hits


def oversized_agents_md(root):
    """超过上限的 AGENTS.md：{相对路径: 字节}。"""
    return {p: n for p, n in agents_md_sizes(root).items() if n > L2_MAX}


def size_message(over):
    """超限时的失败说明：报出文件和大小，写清怎么精简。"""
    return ('AGENTS.md 超过 8KB（8192 字节）：' + '、'.join(f'{p}（{n} 字节）' for p, n in sorted(over.items()))
            + '。按 L2 规则精简：只留目录职责和成员清单（每个文件一行：放什么），不按任务累积说明，'
              '细节放 L3 头（文件自己的文件头）或 docs/ 里合适的文档；根目录的目录地图同理。')


class RepoDocsTest(unittest.TestCase):
    def test_linked_files_exist(self):
        for doc in [ROOT / 'README.md', ROOT / 'README.zh-CN.md', ROOT / 'README.en.md', ROOT / 'AGENTS.md', ROOT / 'app' / 'AGENTS.md',
                    *(p for p in git_repo_files('docs') if p.parent in (ROOT / 'docs', ROOT / 'docs' / 'archive') and p.suffix == '.md')]:
            text = doc.read_text(encoding='utf-8')
            for rel in re.findall(r'\]\(([^)#:]+)\)', text):
                self.assertTrue((doc.parent / rel).exists(), f'{doc.name} 链接失效：{rel}')

    def test_docs_en_pairs_mutual_links_and_relative_targets(self):
        """docs/en 的每篇英文用户文档都有同名中文原文；两篇顶上互链；英文页里的相对链接都能解析到文件。"""
        en_dir = ROOT / 'docs' / 'en'
        ens = sorted(en_dir.glob('*.md'))
        self.assertGreaterEqual({p.name for p in ens}, {'quickstart.md', 'setup.md', 'usage.md', 'troubleshooting.md',
                                                          'members.md', 'schedules.md', 'wecom.md', 'feishu-menu.md'})
        link_re = re.compile(r'\[[^\]]*\]\((<[^>]+>|[^)\s]+)(?:\s+[^)]*)?\)')
        for en in ens:
            name = en.name
            zh = ROOT / 'docs' / name
            self.assertTrue(zh.is_file(), f'docs/en/{name} 没有对应中文原文')
            en_text = en.read_text(encoding='utf-8')
            zh_text = zh.read_text(encoding='utf-8')
            self.assertIn(f'[中文](../{name})', en_text, f'docs/en/{name} 没有指回中文原文')
            self.assertIn(f'[English](en/{name})', zh_text, f'docs/{name} 没有指向英文版')
            for raw in link_re.findall(en_text):
                target = raw.strip('<>').split('#', 1)[0]
                if not target or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw.strip('<>')): continue
                self.assertTrue((en.parent / target).exists(), f'docs/en/{name} 链接失效：{raw}')

    def test_agents_md_names_no_test_file(self):
        """L1 不随单个测试文件变（棘轮）：AGENTS.md 不写具体的测试文件（test_x.py、tests.test_x、不带后缀的 test_x），只写分法和规矩。
        每条并行分支加测试都来改这一行，变基次次冲突；tests/ 用文件头代替清单，某个测试是干什么的写在它自己的文件头。"""
        # 自测：通配和前缀写法，以及前面紧挨着字母、数字、下划线或点的名字（_test_x.py、latest_x.py、x.tests.test_a），都不是具体文件
        self.assertEqual({}, named_test_files('`test_<功能>.py`、`test_acc_*.py`、`test_acc_` 开头、`test_*_ratchet.py`、`test*.py`、_test_x.py、latest_x.py、x.tests.test_a 都不是具体文件'))
        # 自测：三种写法都算；反斜杠转义、HTML 实体（套两层也算）归一以后一样认得出，行号报原文的
        self.assertEqual({'test_x.py': [2, 3, 4, 5], 'tests.test_repo_docs': [2], 'test_direct': [4]},
                         named_test_files('不列具体文件\n比如 `tests/test_x.py`；只改文档跑 `python3 -m unittest tests.test_repo_docs`\n'
                                          '转义过的 test\\_x.py\n实体写法 test&#95;x.py 和不带后缀的 test_direct\n套了两层 test&amp;#95;x.py'))
        named = named_test_files((ROOT / 'AGENTS.md').read_text(encoding='utf-8'))
        self.assertFalse(named, 'AGENTS.md 写了具体测试文件：' + '、'.join(
            f'{name}（第 {"、".join(map(str, ns))} 行）' for name, ns in sorted(named.items()))
            + '。L1 只写分法和规矩，加测试不改它：这个测试是干什么的写在它自己的文件头（第一行一句话，再写 Input、Output、Pos）；'
              '要在 AGENTS.md 里指一类测试就用通配写法（`test_acc_*.py`、`test_*_ratchet.py`）。清单不用手写：ls tests/，每个文件头第一行是它测什么。')

    def test_agents_md_names_no_app_module(self):
        """L1 不随单个模块变（棘轮）：AGENTS.md 不写 app/ 下具体的模块文件名（.py、.mjs、.sh），app/ 一行只留层次和规矩。
        加模块只改 app/AGENTS.md（L2）；scripts/ 下的脚本不在此列。"""
        names = {'bridge.py', 'tasks.py', 'agy_hook.sh', 'wecom_gateway.mjs'}
        # 自测：scripts/ 下的脚本、前面紧挨着下划线的名字、后缀后面还带字母的不算；带目录的、转义过的、实体写法的按名字认，行号报原文的
        self.assertEqual({'bridge.py': [2], 'agy_hook.sh': [2, 3], 'tasks.py': [3]},
                         named_app_modules('scripts/ 下的 scaffold.py、split_tests.py、ids.sh 不归这道闸管\n'
                                           'app/bridge.py、hooks/agy_hook.sh、x_bridge.py、bridge.pyc\n'
                                           '实体写法 agy&#95;hook.sh 和转义过的 tasks\\.py', names))
        found = named_app_modules((ROOT / 'AGENTS.md').read_text(encoding='utf-8'), app_module_files(ROOT))
        self.assertFalse(found, 'AGENTS.md 写了 app/ 下具体的模块文件名：' + '、'.join(
            f'{name}（第 {"、".join(map(str, ns))} 行）' for name, ns in sorted(found.items()))
            + '。L1 的 app/ 一行只留层次和规矩，加模块不改它：这个模块管什么写进 app/AGENTS.md（L2）；'
              '规矩里要用到它就写模块名（bridge、tasks），不带后缀。')

    def test_agents_md_gates_read_the_root_file(self):
        """自测，钉住两道闸扫的确实是根目录的 AGENTS.md。在临时目录里造一个假仓库根，拿真闸跑：
        只往 app/AGENTS.md（L2，模块清单本来就在那里）里点名，两道闸都过；往根目录那份写回名字才红。
        顺带钉住 app/ 闸认的范围：.py、.mjs、.sh，子目录里的也算，.json 不算。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'app' / 'hooks').mkdir(parents=True)
            for f in ('delivery.py', 'wecom_gateway.mjs', 'hooks/agy_hook.sh', 'deps.json'): (root / 'app' / f).write_text('')
            (root / 'AGENTS.md').write_text('根目录这份不点名\n'); (root / 'app' / 'AGENTS.md').write_text('`delivery.py`、`agy_hook.sh` 投递\n')
            old = globals()['ROOT']; globals()['ROOT'] = root
            self.addCleanup(globals().__setitem__, 'ROOT', old)
            tests = RepoDocsTest('test_agents_md_names_no_test_file'); app = RepoDocsTest('test_agents_md_names_no_app_module')
            tests.test_agents_md_names_no_test_file(); app.test_agents_md_names_no_app_module()   # L2 点名模块：不归这两道闸管
            (root / 'AGENTS.md').write_text('根目录这份写回了 `test_direct.py`\n')
            with self.assertRaises(AssertionError) as cm: tests.test_agents_md_names_no_test_file()
            self.assertIn('test_direct.py（第 1 行）', str(cm.exception)); app.test_agents_md_names_no_app_module()
            (root / 'AGENTS.md').write_text('`deps.json` 不是模块\n')
            app.test_agents_md_names_no_app_module(); tests.test_agents_md_names_no_test_file()
            (root / 'AGENTS.md').write_text('根目录这份写回了 `delivery.py`、`wecom_gateway.mjs`、`agy_hook.sh`\n')
            with self.assertRaises(AssertionError) as cm: app.test_agents_md_names_no_app_module()
            for name in ('delivery.py', 'wecom_gateway.mjs', 'agy_hook.sh'): self.assertIn(f'{name}（第 1 行）', str(cm.exception))
            self.assertIn('app/AGENTS.md', str(cm.exception)); tests.test_agents_md_names_no_test_file()

    def test_agents_md_size_limit(self):
        """仓库里每个 AGENTS.md 不超过 8KB。L2（app/AGENTS.md、docs/AGENTS.md）只写目录职责和成员清单，不按任务累积说明；
        根目录那份（L1）和其余 AGENTS.md 一样卡。超了按 L2 规则精简，细节放 L3 头或 docs。"""
        sizes = agents_md_sizes(ROOT)
        for p in ('AGENTS.md', 'app/AGENTS.md', 'docs/AGENTS.md'): self.assertIn(p, sizes, f'没量到 {p}')   # 自测：仓库里的 AGENTS.md 都量到了
        over = oversized_agents_md(ROOT)
        self.assertFalse(over, size_message(over))

    def test_size_gate_reads_every_agents_md(self):
        """自测：在临时目录里造一个假仓库（放在名叫 _tmp 的目录下，跟园丁的工作树一样），量的是每一份 AGENTS.md（子目录里的也算）；
        仓库里的 .git 和 _tmp 目录不进去，正好 8192 字节不算超，多一字节就红，失败说明里有文件、大小和“按 L2 规则精简，细节放 L3 头或 docs”。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / '_tmp' / 'wt'
            for rel in ('AGENTS.md', 'app/AGENTS.md', 'docs/AGENTS.md', 'docs/archive/AGENTS.md', '.git/AGENTS.md', '_tmp/x/AGENTS.md', 'app/_tmp/AGENTS.md'):
                p = root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b'x' * (L2_MAX if rel == 'docs/AGENTS.md' else 10))
            self.assertEqual({'AGENTS.md': 10, 'app/AGENTS.md': 10, 'docs/AGENTS.md': L2_MAX, 'docs/archive/AGENTS.md': 10}, agents_md_sizes(root))
            self.assertEqual({}, oversized_agents_md(root))
            (root / 'app' / 'AGENTS.md').write_bytes(b'x' * (L2_MAX + 1)); (root / 'docs' / 'archive' / 'AGENTS.md').write_bytes(b'y' * 9000)
            msg = size_message(oversized_agents_md(root))
            self.assertIn('app/AGENTS.md（8193 字节）', msg); self.assertIn('docs/archive/AGENTS.md（9000 字节）', msg)
            for w in ('按 L2 规则精简', '细节放 L3 头', 'docs/'): self.assertIn(w, msg)

    def test_upgrade_wait_metadata_matches_the_documented_release(self):
        """UPGRADE.json 的 wait_below、CHANGELOG 标注、guide 的实现记录三处一致。"""
        wait = json.loads((ROOT / 'UPGRADE.json').read_text())['wait_below']
        self.assertRegex(wait, r'^\d+\.\d+\.\d+$')
        ch = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        sec = ch.split(f'## [{wait}]', 1)[1].split('\n## [', 1)[0]
        self.assertIn('**升级会等任务跑完**', sec.splitlines()[0])
        guide = (ROOT / 'docs' / 'guide.md').read_text(encoding='utf-8')
        line = next(x for x in guide.splitlines() if x.startswith(f'- {wait}'))
        self.assertIn(f'wait_below` 是 `{wait}', line)

    def test_gateway_notes_and_retired_cardtoast_keys_stay_current(self):
        """R3 说明回归：不再写“所有卡即时换成已处理卡/网关停了就会退回”；第二轮后废弃的同步 toast 键不再回来。说明随 5.5.0 发布，读已发布的那一节。"""
        ch = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        released = ch.split('## [5.5.0]', 1)[1].split('\n## [', 1)[0]
        self.assertNotIn('即时换成已处理的卡片', released)
        self.assertNotIn('网关停了会退回', released)
        self.assertIn('权限审批卡的按钮同步置为“处理中”', released)
        self.assertIn('`ready` 后一分钟没连上', released)
        i18n = (ROOT / 'app' / 'i18n.py').read_text(encoding='utf-8')
        for key in ('perm_once', 'perm_always', 'perm_deny', 'back', 'talk'):
            self.assertNotIn(f'"cardtoast.{key}"', i18n)

    def test_every_style_has_label(self):
        styles = [p for p in git_repo_files('app/rules') if p.parent == TEMPLATES / 'rules' and p.name.startswith('style-') and p.suffix == '.md']
        self.assertGreaterEqual(len(styles), 4)
        for s in styles:
            self.assertTrue(s.read_text(encoding='utf-8').startswith('<!-- label: '), s.name)

    def test_config_example_keys_documented(self):
        """app/config.example.json 里的每个键（不含下划线开头的说明键和 providers 里用户自己起的提供方名字）
        都要在 docs/config.md 里有说明；只查键在不在，不钉默认值。"""
        ex = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        doc = (ROOT / 'docs' / 'config.md').read_text(encoding='utf-8')
        missing = []
        def walk(obj, prefix=''):
            if not isinstance(obj, dict): return
            for k, v in obj.items():
                if k.startswith('_') or prefix.endswith('providers'): continue
                path = prefix + '.' + k if prefix else k
                if k not in doc and path not in doc: missing.append(path)
                if isinstance(v, dict): walk(v, path)
        walk(ex)
        self.assertEqual([], missing, 'config.example.json 的键在 docs/config.md 没有说明：\n' + '\n'.join(missing))

    def test_readme_zh_cn_talk_and_no_real_ids(self):
        """README.zh-CN.md 写到 /talk，且不含真实 ID 和实例数据（主人名字、用户名、设备名、家目录）。"""
        text = (ROOT / 'README.zh-CN.md').read_text(encoding='utf-8')
        self.assertIn('/talk', text)
        self.assertNotRegex(text, REAL_ID, 'README.zh-CN.md 含疑似真实 ID')
        sys.path.insert(0, str(ROOT / 'tests')); from test_accept_static import instance_words
        for w in instance_words():
            self.assertNotIn(w, text, f'README.zh-CN.md 含实例数据：{w}')

    def test_no_real_ids_in_repo(self):
        sys.path.insert(0, str(ROOT / 'tests')); from test_accept_static import instance_words
        hits = repo_file_hits(ROOT, instance_words())   # 主人名字、用户名、设备名、家目录：整个仓库（含 tests）都不能有
        self.assertEqual([], hits, '\n'.join(f'{rel} {why}' for rel, why in hits))

    def test_id_scan_reads_a_checkout_under_tmp(self):
        """自测：造一个临时仓库，放在名叫 _tmp 的目录下（园丁的工作树就是），里面放一个带假真实 ID 的文件和一个含实例词的文件，
        扫描要报出这两个；仓库自己的 .git、_tmp 目录下面的不算，仓库所在的 _tmp 不影响。"""
        fake = 'ou' + '_0f1e2d3c4b5a'   # 拼出来写，免得这个文件自己被扫到
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / '_tmp' / 'wt'
            for rel in ('README.md', 'app/bridge.py', 'docs/guide.md', '.git/objects/x.md', '_tmp/verify/x.json'):
                p = root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text('干净的\n', encoding='utf-8')
            self.assertEqual([], repo_file_hits(root, ['主人名字']))
            (root / 'app' / 'bridge.py').write_text(f'OWNER = "{fake}"\n', encoding='utf-8')
            (root / 'docs' / 'guide.md').write_text('主人名字装的\n', encoding='utf-8')
            (root / '.git' / 'objects' / 'x.md').write_text(f'{fake} 主人名字\n', encoding='utf-8')
            (root / '_tmp' / 'verify' / 'x.json').write_text(f'"{fake}"\n', encoding='utf-8')
            self.assertEqual([('app/bridge.py', '含疑似真实 ID'), ('docs/guide.md', '含实例数据')], sorted(repo_file_hits(root, ['主人名字'])))


if __name__ == '__main__':
    unittest.main()
