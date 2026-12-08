"""自动更新批 B 的盲验收：产品自身新版提醒与 auto_patch、/status 的新版行、software-factory 对 pstack 上游的跟踪、跳过和议题草稿。

Input:  test_accept_flow.Inst 的临时实例；产品发布源是临时目录里的本地 git 仓库，pstack 上游是另一个 file:// 本地仓库；不连网、不连真 IM、不动真 gh
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按 contract.md 写；走更新节拍、/status、/packs 这些公开入口，断言写意思不卡字面；内容全是虚构的

对约定没写死之处的假设：每天那拍从 bridge.updates_kick() 进；测试把 updates 状态的 last 拨回 0 表示到了下一天。
行为夹具把机器可读上游清单放在 NOTICE.md 旁的 upstream.json（约定允许的一种），文件路径按仓库相对路径写，并用 version_file 指明版本文件。
议题确认命令照批 A 的形状类推到 /packs issue software-factory send。
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402

CUR = '9.9.0'
NEW_PATCH = '9.9.1'
NEW_MINOR = '9.10.0'
UP0 = '0.15.51'
UP1 = '0.15.52'
UP2 = '0.15.53'
PACK = 'software-factory'


def git(*args, cwd=None):
    r = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(f"git {' '.join(args)} 失败：{(r.stdout + r.stderr)[-500:]}")
    return r.stdout.strip()


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')


def sha(text):
    return 'sha256:' + hashlib.sha256(text.encode('utf-8')).hexdigest()


class UpstreamRepo:
    """假的 pstack 上游：一个 file:// 能 clone 的本地 git 仓库。version 同时写进几种常见清单位置并打 tag，目录和文件内容由测试控制。"""

    def __init__(self, root):
        self.root = Path(root)
        self.dir = self.root / 'pstack'
        self.dir.mkdir(parents=True)
        git('init', '-q', '-b', 'main', str(self.root))
        for k, v in (('user.email', 'upstream@example.test'), ('user.name', 'upstream')): git('config', k, v, cwd=self.root)
        self.files = {'alpha.md': ' alpha 初稿\n', 'beta.md': ' beta 初稿\n'}
        self.write(UP0, self.files)

    @property
    def url(self):
        return 'file://' + str(self.root)

    def write(self, version, files):
        self.files = dict(files)
        for name, text in self.files.items():
            p = self.dir / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding='utf-8')
        (self.dir / 'VERSION').write_text(version + '\n', encoding='utf-8')
        write_json(self.dir / 'package.json', {'name': 'pstack', 'version': version})
        write_json(self.dir / 'plugin.json', {'name': 'pstack', 'version': version})
        git('add', '.', cwd=self.root)
        git('commit', '-qm', 'pstack ' + version, cwd=self.root)
        git('tag', '-f', 'v' + version, cwd=self.root)

    def change(self, version, path, text):
        files = dict(self.files)
        files[path] = text
        self.write(version, files)


class ProductSource:
    """假的产品升级来源：seed 是“远端”，src 是实例记录的本地源码克隆。全程本地 git，不 push、不联网。"""

    def __init__(self, root, upstream):
        self.root = Path(root)
        self.seed = self.root / 'product-remote'
        self.src = self.root / 'product-source'
        self.upstream = upstream
        self.sections = [(CUR, ['首个虚构版本'])]
        self.notes = {}
        self.wait_below = ''
        self.seed.mkdir(parents=True)
        git('init', '-q', '-b', 'main', str(self.seed))
        for k, v in (('user.email', 'release@example.test'), ('user.name', 'release')): git('config', k, v, cwd=self.seed)
        self.write_files(CUR)
        git('add', '.', cwd=self.seed)
        git('commit', '-qm', 'release ' + CUR, cwd=self.seed)
        git('clone', '-q', str(self.seed), str(self.src), cwd=self.root)
        self.initial_commit = git('rev-parse', 'HEAD', cwd=self.src)

    def upstream_manifest(self):
        files = []
        for name in sorted(self.upstream.files):
            rel = 'pstack/' + name
            files.append({'path': rel, 'sha256': sha(self.upstream.files[name]), 'hash': sha(self.upstream.files[name])})
        return {
            'repo': self.upstream.url,
            'repository': self.upstream.url,
            'directory': 'pstack',
            'version': UP0,
            'version_file': 'pstack/VERSION',
            'version_path': 'pstack/VERSION',
            'files': files,
        }

    def write_pack(self):
        dst = self.seed / 'app' / 'packs' / PACK
        if dst.exists(): shutil.rmtree(dst)
        shutil.copytree(A.APP / 'packs' / PACK, dst)
        manifest = self.upstream_manifest()
        pj = dst / 'pack.json'
        data = json.loads(pj.read_text(encoding='utf-8'))
        for key in list(data):
            if 'upstream' in key.lower() and isinstance(data.get(key), dict):
                data[key] = manifest   # 实现若选用 pack.json 记上游，这里换成假上游；不新增 schema 还没认的字段
        write_json(pj, data)
        write_json(dst / 'upstream.json', manifest)

    def write_tests(self):
        td = self.seed / 'tests'
        td.mkdir(parents=True, exist_ok=True)
        passing = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
        for name in ('test_acc_pack.py', 'test_pack.py'): (td / name).write_text(passing, encoding='utf-8')

    def changelog(self):
        out = ['# 更新日志', '']
        for version, bullets in self.sections:
            out.append('## ' + version)
            out.extend('- ' + x for x in bullets)
            out.append('')
        return '\n'.join(out)

    def write_files(self, version):
        (self.seed / 'VERSION').write_text(version + '\n', encoding='utf-8')
        upgrade = {'notes': dict(self.notes)}
        if self.wait_below: upgrade['wait_below'] = self.wait_below
        write_json(self.seed / 'UPGRADE.json', upgrade)
        (self.seed / 'CHANGELOG.md').write_text(self.changelog(), encoding='utf-8')
        self.write_pack()
        self.write_tests()

    def publish(self, version, bullets, notes=None, wait_below=''):
        self.sections.insert(0, (version, bullets))
        self.notes = dict(notes or {})
        self.wait_below = wait_below
        self.write_files(version)
        git('add', '.', cwd=self.seed)
        git('commit', '-qm', 'release ' + version, cwd=self.seed)

    def break_pack_json_in_clone(self):
        """正在跑的源码树里的包坏掉：上游跟踪自检应当失败。只改 clone 的工作树，不改“远端”。"""
        (self.src / 'app' / 'packs' / PACK / 'pack.json').write_text('{ broken json', encoding='utf-8')

    def detach_remote(self):
        away = self.root / 'product-remote-away'
        if away.exists(): shutil.rmtree(away)
        os.rename(self.seed, away)
        self.seed = away


class Case(TB.ProductThreadsCase):
    """实例底座：只留产品自身更新这条线；工具更新和底层 Agent 更新的外部探测都用不联网的替身。"""

    def setUp(self):
        super().setUp()
        self.e = A.Inst(self, self.patch_cfg)
        self.b, self.u = self.e.b, self.e.b.updates
        self.owner, self.upgrades = [], []
        self.b.owner_say = lambda text: self.owner.append(text) or True

        def upgrade_request(ev):
            self.upgrades.append(dict(ev))
            return '升级已登记'
        self.b.upgrade_request = upgrade_request
        self.b.agent_updates.tick = lambda *a, **k: None   # 批 B 不看底层 Agent；那条线有自己的验收
        self.u.current = lambda tool: ''                   # 不测 lark-cli/npm 等工具更新
        self.u.latest = lambda tool: ('', '')
        self.u.baseline = lambda: None

        self.upstream = UpstreamRepo(self.e.base / 'pstack-upstream')
        self.source = ProductSource(self.e.base / 'product', self.upstream)
        self.b.META.update(version=CUR, source=str(self.source.src), commit=self.source.initial_commit, service='yb-acc-autoupd-b')
        self.b.CFG.setdefault('updates', {})['issue_repo'] = 'example/yonty-issues'
        self.gh_log = self.e.base / 'gh-calls.jsonl'
        gh = self.e.bin / 'gh'
        gh.write_text('#!/usr/bin/env python3\nimport json, sys\nopen(' + repr(str(self.gh_log)) + ', "a", encoding="utf-8").write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\\n")\n', encoding='utf-8')
        gh.chmod(0o755)

    def patch_cfg(self, cfg):
        cfg['updates'] = {'enabled': True}

    def kick(self, force=True):
        """走服务的更新节拍。force 把“每天一次”的上一拍拨回，等价于第二天再看。"""
        if force: self.u.put(last=0)
        th = self.b.updates_kick()
        if th is not None:
            th.join(20)
            self.assertFalse(th.is_alive(), '更新节拍 20 秒还没收尾')

    def publish_patch(self, version=NEW_PATCH, notes=None, wait_below=''):
        self.source.publish(version, ['修复提醒漏发', '改进升级说明'], notes=notes, wait_below=wait_below)

    def notices(self, needle):
        return [x for x in self.owner if needle in x]

    def slash(self, text, sender=A.OWNER, chat='oc_p', chat_type='p2p'):
        return self.b.service_command(self.e.ev(text, sender=sender, chat=chat, chat_type=chat_type))

    def status(self):
        out = self.slash('/status')
        self.assertIsInstance(out, str, '/status 应当由服务直接回文字')
        return out

    def decision_lines(self):
        p = self.e.inst / 'state' / 'decisions.jsonl'
        return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()] if p.exists() else []

    def force_product_failure(self):
        self.source.detach_remote()

    def upstream_notice(self, version=UP1):
        return '\n'.join(self.notices(version))

    def make_changed_upstream(self, version=UP1):
        self.upstream.change(version, 'alpha.md', 'alpha 上游已经改写\n')

    def changed_upstream_notice(self, version=UP1):
        self.make_changed_upstream(version)
        self.kick()
        return self.upstream_notice(version)

    def issue_drafts(self):
        root = self.e.inst / 'state'
        out = []
        if root.exists():
            for p in root.rglob('*.md'):
                try: text = p.read_text(encoding='utf-8')
                except UnicodeDecodeError: continue
                if PACK in text or 'pstack' in text or '软件工厂' in text: out.append(text)
        return out

    def gh_calls(self):
        return [json.loads(x) for x in self.gh_log.read_text(encoding='utf-8').splitlines()] if self.gh_log.exists() else []


class ProductUpdateTest(Case):
    def test_new_version_notice_once_with_facts_and_no_autopatch_by_default(self):
        """约定 1、2：有新版私聊主人一次，带来源/目标、CHANGELOG 要点和 /upgrade；auto_patch 缺省关，只提醒不升。"""
        self.publish_patch()
        self.kick()
        hits = self.notices(NEW_PATCH)
        self.assertEqual(len(hits), 1, self.owner)
        text = hits[0]
        self.assertIn(CUR, text); self.assertIn(NEW_PATCH, text)
        self.assertIn('修复提醒漏发', text); self.assertIn('改进升级说明', text)
        self.assertRegex(text, r'人工|manual')
        self.assertRegex(text, r'任务|task')
        self.assertIn('/upgrade', text)
        self.assertEqual(self.upgrades, [], 'auto_patch 没开，补丁版也不能自动升')
        self.kick()
        self.assertEqual(len(self.notices(NEW_PATCH)), 1, '同一版第二天也只能再提醒零次：整轮只发过一次')

    def test_updates_disabled_means_no_check_until_enabled(self):
        """约定 1：updates.enabled 关了不查；打开以后同一发布源再查就能看到新版。"""
        self.b.CFG['updates']['enabled'] = False
        self.publish_patch()
        self.kick()
        self.assertEqual(self.notices(NEW_PATCH), [], self.owner)
        self.b.CFG['updates']['enabled'] = True
        self.kick()
        self.assertEqual(len(self.notices(NEW_PATCH)), 1, self.owner)

    def test_unreachable_source_keeps_last_result_and_writes_one_decision(self):
        """约定 1：发布源查不到不是主人面前的错误；保留上次结果，决策日志只记一条。"""
        self.publish_patch()
        self.kick()
        self.assertEqual(len(self.notices(NEW_PATCH)), 1, self.owner)
        before_status = self.status()
        self.assertIn(NEW_PATCH, before_status)
        self.source.publish('9.9.2', ['不该被读到的新版'])
        self.owner.clear()
        before = len(self.decision_lines())
        self.force_product_failure()
        self.kick()
        self.assertEqual(self.notices('9.9.2'), [], '源断了不能按看不见的新版提醒')
        st = self.status()
        self.assertIn(NEW_PATCH, st, '源断了仍保留上次查到的结果')
        self.assertNotIn('9.9.2', st)
        rows = self.decision_lines()[before:]
        self.assertEqual(len(rows), 1, rows)
        blob = json.dumps(rows[0], ensure_ascii=False).lower()
        self.assertTrue(any(w in blob for w in ('update', '升级', '更新', 'yonty')), rows[0])

    def test_status_has_upgrade_line_only_when_new_version_exists(self):
        """约定 3：主人私聊 /status 有新版时有一行“有新版 X，发 /upgrade 升”；没有新版不显示。"""
        self.kick()
        st = self.status()
        self.assertIsNone(re.search(r'有新版\s*9\.', st), st)
        self.publish_patch()
        self.kick()
        st = self.status()
        self.assertRegex(st, r'有新版\s*' + re.escape(NEW_PATCH))
        self.assertIn('/upgrade', st)

    def test_auto_patch_on_upgrades_patch_once_and_reports(self):
        """约定 2：开关打开、纯补丁、没人工作步骤时，自动走 /upgrade 的同一条路；同一版只试一次，结果告诉主人。"""
        self.b.CFG['updates']['auto_patch'] = True
        self.publish_patch()
        self.kick()
        self.assertEqual(len(self.upgrades), 1, self.owner)
        text = '\n'.join(self.owner)
        self.assertRegex(text, r'(?i)自动.*(?:升|更新)|auto'); self.assertIn('升级已登记', text)
        self.kick()
        self.assertEqual(len(self.upgrades), 1, '同一版只能自动试一次')

    def test_auto_patch_does_not_upgrade_minor_release(self):
        """约定 2：开着 auto_patch，次版本/主版本也只提醒不自动升。"""
        self.b.CFG['updates']['auto_patch'] = True
        self.source.publish(NEW_MINOR, ['minor 版'])
        self.kick()
        self.assertEqual(self.upgrades, [])
        text = self.notices(NEW_MINOR)[-1]
        self.assertIn('/upgrade', text)

    def test_auto_patch_does_not_upgrade_patch_with_manual_steps(self):
        """约定 2：补丁版但 UPGRADE.json 写了这版的人工步骤，开着 auto_patch 也只提醒；人工步骤要写进提醒。"""
        self.b.CFG['updates']['auto_patch'] = True
        self.publish_patch(notes={NEW_PATCH: '先备份实例配置'}, wait_below='9.9.9')
        self.e.task(title='升级时还在跑的活')
        self.kick()
        self.assertEqual(self.upgrades, [])
        text = self.notices(NEW_PATCH)[-1]
        self.assertIn('先备份实例配置', text)
        self.assertRegex(text, r'(?i)等任务|任务跑完|wait')
        self.assertIn('/upgrade', text)

    def test_auto_patch_waits_for_running_tasks_inside_wait_below_range(self):
        """约定 2：当前版本落在 wait_below 要求等任务的范围，且有任务在跑，不自动升；任务跑完后同一版才可以在空闲时升。"""
        self.b.CFG['updates']['auto_patch'] = True
        self.publish_patch(wait_below='9.9.9')
        running = self.e.task(title='还在跑的活')
        self.kick()
        self.assertEqual(self.upgrades, [], 'wait_below 范围内还有任务在跑，不能自动升')
        self.e.t.update(running['id'], status='done', _force=True)
        self.kick()
        self.assertEqual(len(self.upgrades), 1, self.owner)

    def test_auto_patch_may_start_with_running_task_outside_wait_below_range(self):
        """约定 2 的边界：这次升级不在 wait_below 要求等任务的范围，补丁版即使有任务在跑也可以走 /upgrade；wait_below 不是“任何任务都一律挡住”的另一种写法。"""
        self.b.CFG['updates']['auto_patch'] = True
        self.publish_patch(wait_below='9.9.0')
        self.e.task(title='不受这次升级影响的活')
        self.kick()
        self.assertEqual(len(self.upgrades), 1, self.owner)


class PackUpstreamTest(Case):
    def test_new_upstream_with_unchanged_files_is_followed_once(self):
        """约定 5：上游有新版本、包自检通过、依据文件没变，记录跟上新版并告诉主人；同一版不重复说。"""
        self.upstream.write(UP1, dict(self.upstream.files))
        self.kick()
        hits = self.notices(UP1)
        self.assertEqual(len(hits), 1, self.owner)
        text = hits[0]
        self.assertTrue('软件工厂' in text or PACK in text, text)
        self.assertIn('pstack', text)
        self.assertIn(UP0, text); self.assertIn(UP1, text)
        self.assertRegex(text, r'文件没变|依据的文件没有变|unchanged')
        self.assertRegex(text, r'已跟上|跟上|followed')
        self.kick()
        self.assertEqual(len(self.notices(UP1)), 1, '记录已经跟上后，不能再重复报喜')

    def test_changed_upstream_files_are_named_with_two_options(self):
        """约定 5：依据的上游文件变了就不动记录，告诉主人哪几个文件变了，并给 skip / issue 两个选项。"""
        text = self.changed_upstream_notice()
        self.assertTrue(text, self.owner)
        self.assertIn('alpha.md', text)
        self.assertIn('/packs skip software-factory', text)
        self.assertIn('/packs issue software-factory', text)
        self.assertNotRegex(text, r'已跟上')

    def test_changed_upstream_does_not_move_recorded_version(self):
        """约定 5 的“不动”：UP1 的依据文件变了不能记成已跟上；UP2 把文件改回依据内容后，应当按仍停在 UP0 的记录跟上 UP2。"""
        self.make_changed_upstream(UP1)
        self.kick()
        self.assertTrue(self.notices(UP1), self.owner)
        original = {'alpha.md': ' alpha 初稿\n', 'beta.md': ' beta 初稿\n'}
        self.upstream.write(UP2, original)
        self.owner.clear()
        self.kick()
        hits = self.notices(UP2)
        self.assertTrue(hits, self.owner)
        self.assertRegex(hits[-1], r'文件没变|依据的文件没有变|unchanged')
        self.assertRegex(hits[-1], r'已跟上|跟上|followed')

    def test_skip_command_suppresses_that_upstream_version(self):
        """约定 5：主人选 /packs skip software-factory 后，这一版不再提醒；选项要从主人私聊的公开命令入口进。"""
        self.changed_upstream_notice()
        r = self.slash('/packs skip software-factory')
        self.assertIsInstance(r, str, '服务应当直接回应 /packs skip')
        self.assertRegex(r, r'(?i)不跟|跳过|已记下|skip')
        self.owner.clear()
        self.kick()
        self.assertEqual(self.notices(UP1), [], self.owner)
        self.make_changed_upstream(UP2)
        self.kick()
        self.assertTrue(self.notices(UP2), 'skip 只跳过 UP1，不能连同以后的新版一起压住')

    def test_self_check_failure_blocks_following_and_is_reported(self):
        """约定 5：包自检没过，即使依据文件没变也不能跟上；主人看到的理由要是自检失败，不是文件变化。"""
        self.source.break_pack_json_in_clone()
        self.upstream.write(UP1, dict(self.upstream.files))
        self.kick()
        hits = self.notices(UP1)
        self.assertTrue(hits, self.owner)
        text = hits[-1]
        self.assertRegex(text, r'自检|校验|validate|测试没过|失败')
        self.assertNotRegex(text, r'已跟上')

    def test_issue_command_writes_clean_draft_and_does_not_submit_before_confirmation(self):
        """约定 5 加批 A 9、10：/packs issue 只生成并私聊 Markdown 草稿；草稿不带私人信息，主人确认前不调用 gh 提交。"""
        secret = 'SK-ACC-SECRET-123'
        self.e.task(title='秘密任务 ' + secret)
        self.changed_upstream_notice()
        before = len(self.gh_calls())
        owner_before = len(self.owner)
        r = self.slash('/packs issue software-factory')
        self.assertIsInstance(r, str, '服务应当直接回应 /packs issue')
        self.assertEqual(len(self.gh_calls()), before, '主人还没确认，不能提交议题')
        drafts = self.issue_drafts()
        self.assertTrue(drafts, 'state/ 下应当留下一份 software-factory 的议题草稿')
        draft = drafts[-1]
        owner_text = '\n'.join(self.owner[owner_before:])
        self.assertTrue(PACK in owner_text or 'pstack' in owner_text or '软件工厂' in owner_text or '草稿' in owner_text, owner_text)
        for needle in (PACK, UP0, UP1, 'alpha.md'):
            self.assertIn(needle, draft)
        self.assertTrue(re.search(r'/packs\s+\S+', draft), '草稿里要有复现/演练用的 /packs 命令')
        self.assertIn(platform.machine(), draft)
        self.assertIn(CUR, draft, '草稿里要有 Yonty Bot 版本')
        forbidden = [A.OWNER, A.MATE, secret, str(self.e.inst), str(self.e.work / 'secret'), str(self.e.home)]
        for needle in forbidden:
            self.assertNotIn(needle, draft, '草稿不能带用户名、群和用户 ID、凭据、私人路径、聊天或任务内容')
        self.assertNotIn('小王', draft, '草稿不能带主人名字')

        before_send = len(self.gh_calls())
        r = self.slash('/packs issue software-factory send')
        self.assertIsInstance(r, str, '主人确认命令也应当由服务直接回应')
        TB.wait_until(self, lambda: len(self.gh_calls()) > before_send, timeout=5, msg='主人确认后应提交议题')
        call = ' '.join(self.gh_calls()[-1])
        self.assertIn('example/yonty-issues', call, '议题要提交到 updates.issue_repo 配的仓库')

    def test_pack_upstream_manifest_is_machine_readable_and_notice_dirs_match(self):
        """约定 4、6：仓库里的 software-factory 记下上游仓库、目录、依据版本、依据文件和哈希；NOTICE 写到的目录与包里实际目录对上。
        清单的键名是实现细节，这里按意思核对：有上游仓库地址、pstack 目录、一个不同于包自身版本的上游版本，以及至少一对“上游文件路径 ↔ 64 位哈希”。"""
        root = A.APP / 'packs' / PACK
        pack_data = json.loads((root / 'pack.json').read_text(encoding='utf-8'))
        candidates = [('pack.json', pack_data)]
        for p in sorted(root.glob('*.json')):
            if p.name == 'pack.json': continue
            try: data = json.loads(p.read_text(encoding='utf-8'))
            except (ValueError, UnicodeDecodeError): continue
            if 'upstream' in p.name.lower() or 'notice' in p.name.lower() or 'manifest' in p.name.lower() or 'upstream' in json.dumps(data).lower():
                candidates.append((p.name, data))

        def walk(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield k, v
                    yield from walk(v)
            elif isinstance(obj, list):
                for v in obj: yield from walk(v)

        def strings(obj):
            for k, v in walk(obj):
                if isinstance(k, str): yield k
                if isinstance(v, str): yield v

        def contains(obj, needle):
            return any(needle in x for x in strings(obj))

        def digest(x):
            return isinstance(x, str) and re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', x)

        def pathlike(x):
            return isinstance(x, str) and not x.startswith(('http://', 'https://', 'builtin://', 'file://')) and \
                   (x.endswith(('.md', '.json', '.py', '.sh', '.txt')) or '/' in x)

        def one_pair(obj):
            if isinstance(obj, dict):
                vals = list(obj.values())
                if any(pathlike(x) for x in vals) and any(digest(x) for x in vals): return True
                if any(pathlike(k) and digest(v) for k, v in obj.items()): return True
                return any(one_pair(v) for v in vals)
            if isinstance(obj, list): return any(one_pair(v) for v in obj)
            return False

        def valid(data):
            versions = [x for x in strings(data) if re.fullmatch(r'\d+\.\d+\.\d+', x)]
            return (contains(data, 'cursor/plugins') and contains(data, 'pstack')
                    and any(v != pack_data.get('version') for v in versions) and one_pair(data))

        good = [name for name, data in candidates if valid(data)]
        self.assertTrue(good, 'pack.json 或 NOTICE.md 旁的清单里要有机器可读的上游记录（仓库、目录、依据版本、文件和哈希）')

        notice = (root / 'NOTICE.md').read_text(encoding='utf-8')
        actual = sorted(p.name for p in root.iterdir() if p.is_dir())
        for name in actual:
            self.assertIn(name, notice, f'NOTICE.md 没写到实际目录 {name}')
        for obsolete in ('workflow/', 'kit/'):
            self.assertNotIn(obsolete, notice, f'NOTICE.md 写到了包里不存在的 {obsolete}')


if __name__ == '__main__':
    unittest.main()
