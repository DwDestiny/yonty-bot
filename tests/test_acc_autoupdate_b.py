"""自动更新批 B 的盲验收：产品自身新版提醒与 auto_patch、/status 的新版行。

Input:  test_accept_flow.Inst 的临时实例；产品发布源是临时目录里的本地 git 仓库；不连网、不连真 IM、不动真 gh
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按 contract.md 写；走更新节拍、/status 这些公开入口，断言写意思不卡字面；内容全是虚构的

对约定没写死之处的假设：每天那拍从 bridge.updates_kick() 进；测试把 updates 状态的 last 拨回 0 表示到了下一天。
"""
import json
import os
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


def git(*args, cwd=None):
    r = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(f"git {' '.join(args)} 失败：{(r.stdout + r.stderr)[-500:]}")
    return r.stdout.strip()


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')



class ProductSource:
    """假的产品升级来源：seed 是“远端”，src 是实例记录的本地源码克隆。全程本地 git，不 push、不联网。"""

    def __init__(self, root):
        self.root = Path(root)
        self.seed = self.root / 'product-remote'
        self.src = self.root / 'product-source'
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
        self.write_tests()

    def publish(self, version, bullets, notes=None, wait_below=''):
        self.sections.insert(0, (version, bullets))
        self.notes = dict(notes or {})
        self.wait_below = wait_below
        self.write_files(version)
        git('add', '.', cwd=self.seed)
        git('commit', '-qm', 'release ' + version, cwd=self.seed)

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

        self.source = ProductSource(self.e.base / 'product')
        self.b.META.update(version=CUR, source=str(self.source.src), commit=self.source.initial_commit, service='yb-acc-autoupd-b')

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




if __name__ == '__main__':
    unittest.main()
