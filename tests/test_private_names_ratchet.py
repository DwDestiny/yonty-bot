"""私有内部名棘轮：公开仓库正文不写作者内部项目、内部工作规则名；个人标识不进仓库，要查时从仓库外传入。

Input:  git 文件清单里的仓库文件（内部名和私有路径不扫 tests/，测试夹具允许故意造私密形状；
        环境变量 YB_PRIVATE_NAMES 给出个人标识时连 tests/ 一起扫，没给就跳过这一组）
Output: unittest 结果
Pos:    tests/ 下的静态棘轮。内部名单在源码里拆开拼，避免这个测试自己触发仓库扫描；
        个人标识名单只从环境变量读；前身名称只许留在 CHANGELOG、docs/archive/ 的历史说明里
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from bases import repo_files  # noqa: E402


def cat(*parts):
    return ''.join(parts)


INTERNAL_NAMES = [
    cat('term', 'via'),
    cat('Vibe', 'Manager'),
    cat('testing', '-rules'),
    cat('development', '-rules'),
    cat('ci', '-rules'),
    cat('dispatch', '-rules'),
    cat('usage', '-rules'),
    cat('expression', '-rules'),
]
PRIVATE_PATHS = [
    cat('~', '/wiki'),
    cat('~', '/notes/kb'),
    cat('~', '/personal'),
]
LEGACY_NAME = cat('feishu', '-claude', '-bot')
PERSONAL_ENV = 'YB_PRIVATE_NAMES'


def personal_names():
    """仓库外传入的个人标识名单；没给就是空组。"""
    return [x.strip().lower() for x in os.environ.get(PERSONAL_ENV, '').split(',') if x.strip()]


def base_names():
    return [x.lower() for x in INTERNAL_NAMES + PRIVATE_PATHS]


def default_names():
    return base_names() + personal_names()


def scanned_files():
    """仓库正文：git 管着的非测试文件。测试夹具不扫；二进制按忽略错误解码，图片和压缩包不会阻断。"""
    for p in repo_files():
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith('tests/') or not p.is_file():
            continue
        yield p, rel


def hits_in_text(text, rel, names=None):
    """一份文本里的禁用名命中：[(相对路径, 行号, 名字)]。大小写不敏感；names 不给时按当前环境拼名单。"""
    active = default_names() if names is None else names
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        for name in active:
            if name in low:
                out.append((rel, lineno, name))
    return out


def legacy_hits_in_text(text, rel):
    return hits_in_text(text, rel, [LEGACY_NAME])


def legacy_allowed(rel):
    return rel == 'CHANGELOG.md' or rel.startswith('docs/archive/')


def repo_text(p):
    return p.read_bytes().decode('utf-8', 'ignore')


def scan_repo():
    internal, legacy, personal = [], [], []
    for p, rel in scanned_files():
        text = repo_text(p)
        internal += hits_in_text(text, rel, base_names())
        for hit in legacy_hits_in_text(text, rel):
            if not legacy_allowed(rel):
                legacy.append(hit)
    extra = personal_names()
    if extra:
        for p in repo_files():
            if not p.is_file(): continue
            rel = p.relative_to(ROOT).as_posix()
            personal += hits_in_text(repo_text(p), rel, extra)
    return internal, legacy, personal


def explain(hits):
    return '；'.join(f'{rel}:{line} 有 {name}' for rel, line, name in hits[:30])


class PrivateNamesRatchet(unittest.TestCase):
    def test_scanner_recognizes_joined_names_case_insensitively(self):
        sample = ('第一行\n'
                  + cat('TERM', 'VIA') + '\n'
                  + cat('vibe', 'manager') + '\n')
        hits = hits_in_text(sample, 'x.md')
        self.assertEqual([(line, name) for _rel, line, name in hits], [(2, cat('term', 'via')), (3, cat('vibe', 'manager'))])

    def test_personal_names_are_optional_and_come_from_environment(self):
        probe = 'person-one\nperson-two\n'
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(hits_in_text(probe, 'x.md'), [])
        with mock.patch.dict(os.environ, {PERSONAL_ENV: 'person-one, PERSON-TWO'}):
            hits = hits_in_text(probe, 'x.md')
        self.assertEqual([(line, name) for _rel, line, name in hits], [(1, 'person-one'), (2, 'person-two')])

    def test_env_personal_scan_includes_tests(self):
        def fake_file(rel, text):
            p = mock.Mock()
            p.relative_to.return_value.as_posix.return_value = rel
            p.is_file.return_value = True
            p.read_bytes.return_value = text.encode()
            return p
        files = [fake_file('app/x.md', 'person-one\n'), fake_file('tests/x.py', 'person-one\n')]
        with mock.patch(__name__ + '.repo_files', return_value=files), mock.patch.dict(os.environ, {PERSONAL_ENV: 'person-one'}):
            _internal, _legacy, personal = scan_repo()
        self.assertEqual([(rel, line, name) for rel, line, name in personal], [('app/x.md', 1, 'person-one'), ('tests/x.py', 1, 'person-one')])

    def test_legacy_rule_allows_only_history(self):
        text = LEGACY_NAME + '\n' + LEGACY_NAME + '\n'
        self.assertEqual(len(legacy_hits_in_text(text, 'x.md')), 2)
        self.assertTrue(legacy_allowed('CHANGELOG.md'))
        self.assertTrue(legacy_allowed('docs/archive/plan-5.0.md'))
        self.assertFalse(legacy_allowed('docs/guide.md'))
        self.assertFalse(legacy_allowed('app/bridge.py'))

    def test_repo_text_has_no_private_internal_names(self):
        internal, legacy, personal = scan_repo()
        problems = []
        if internal:
            problems.append('仓库正文里有作者内部项目、内部工作规则名或私有路径：' + explain(internal))
        if personal:
            problems.append('仓库里有环境变量给出的个人标识：' + explain(personal))
        if legacy:
            problems.append('前身名称只能留在 CHANGELOG、docs/archive/ 的历史说明：' + explain(legacy))
        self.assertEqual([], problems, '\n'.join(problems))


if __name__ == '__main__':
    unittest.main()
