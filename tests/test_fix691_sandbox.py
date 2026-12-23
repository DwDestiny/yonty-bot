"""私密目录工具提醒的收口（fix691）：别的智能体 CLI 不替它报、群聊和同事私聊不广播宿主目录；退场作废范围跳过不存在的可选文件。

Input:  test_accept_flow.Inst 生成的临时实例（真 bwrap）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）；tasks_box._tell_private_tools 和 members_perms.revoke_scopes 的回归
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402


class Fix691SandboxTest(unittest.TestCase):
    """A1 别的智能体 CLI（devin）落在私密目录时，agy 带范围任务搭箱仍不放回、零 progress、记决策；
    A2 普通私密工具只在主人私聊和负责人替主人私聊拆出的子任务里提醒，群聊和同事私聊不广播；
    A3 成员退场作废范围时没有 scope-forced.json 不算失败，断软链和坏 JSON 仍进 left。"""

    def setUp(self):
        self.e = Inst(self)
        self.t, self.h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        old = os.environ.get('PATH', ''); self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        d = self.e.inst / 'state' / 'schedules' / '1'
        d.mkdir(parents=True, exist_ok=True)
        self.scope = d / 'scope.json'
        self.scope.write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))

    def new_task(self, owner=False, **kw):
        x = self.e.task(scope=str(self.scope), thing='带范围', owner=owner, **kw)
        self.t.make_worktree(x)
        return self.t.load(x['id'])

    def new_sched(self, sid, ref, creator):
        """造一条定时运行任务和它的定时记录：origin 照 scheduler.py:720 抄创建它的聊天，创建者主人身份只在定时记录的 creator 上。"""
        d = self.e.inst / 'state' / 'schedules'
        d.mkdir(parents=True, exist_ok=True)
        (d / f'{sid}.json').write_text(json.dumps({'id': sid, 'ref': ref, 'status': 'active', 'creator': creator}), encoding='utf-8')
        x = self.e.task(owner=False, schedule=ref, scope=str(self.scope), thing='定时-' + ref, origin=dict(creator['origin']),
                        requester={'channel': 'feishu', 'id': 'schedule', 'name': '定时任务 ' + ref, 'owner': False})
        self.t.make_worktree(x)
        return self.t.load(x['id'])

    def layout_private_tool(self):
        """PATH 目录里的 ptool 是软链，落在 ~/.ssh/tools/bin/ptool，旁边放一个秘密：搭箱时这一截不放回，报一句人话。"""
        tools = self.h / '.ssh' / 'tools'
        (tools / 'bin').mkdir(parents=True)
        exe = tools / 'bin' / 'ptool'; exe.write_text('#!/bin/sh\necho TOOL-OK\n'); exe.chmod(0o755)
        (tools / 'secret.txt').write_text('NEIGHBOR')
        bindir = self.e.base / 'path-ptool'; bindir.mkdir()
        (bindir / 'ptool').symlink_to(exe)
        os.environ['PATH'] = f'{bindir}:{os.environ["PATH"]}'

    def progress(self, t):
        return [e for e in self.t.events(t['id']) if e.get('private_tool')]

    def test_non_devin_scoped_task_suppresses_devin_private_tool_progress(self):
        """A1：宿主 PATH 有 devin -> ~/.local/share/devin 的软链，agy 带范围任务照样搭箱、不放回那一截，但不写 progress，只留决策日志。"""
        devin = self.h / '.local' / 'share' / 'devin'
        (devin / 'bin').mkdir(parents=True)
        exe = devin / 'bin' / 'devin'; exe.write_text('#!/bin/sh\necho DEVIN-OK\n'); exe.chmod(0o755)
        bindir = self.e.base / 'path-devin'; bindir.mkdir()
        (bindir / 'devin').symlink_to(exe)
        os.environ['PATH'] = f'{bindir}:{os.environ["PATH"]}'
        t = self.new_task(agent='agy')
        a = self.t.sandbox(t)
        self.assertTrue(a, self.t.box_why(t))
        self.assertEqual([], [x for x in a if x == str(devin) or x.startswith(str(devin) + os.sep)], '私密目录下的 devin 被放回箱里了')
        self.assertEqual([], self.progress(t), '别的智能体 CLI 不该替它写 progress：' + json.dumps(self.t.events(t['id']), ensure_ascii=False)[:600])
        dec = [d for d in self.e.decisions() if d.get('kind') == '沙箱不放回' and str(devin) in str(d.get('path'))]
        self.assertTrue(dec, '压掉 progress 的每一项要留在决策日志里：' + json.dumps(self.e.decisions(), ensure_ascii=False)[:600])

    def test_group_task_does_not_broadcast_private_tool_progress_while_owner_dm_does(self):
        """A2：普通私密工具在群聊、只有 chat_id 没有 chat_type 的非主人来源、非主人同事私聊、群聊定时任务、同事私聊定时任务、同事私聊子任务里不广播；
        主人私聊、主人私聊定时任务、无来源定时任务、无来源的老记录和负责人替主人私聊拆出的子任务照常去重发一次。"""
        self.layout_private_tool()
        owner_dm = self.new_task(owner=True)
        self.t.sandbox(owner_dm); self.t.sandbox(owner_dm)   # 两次搭箱同一句只说一次
        self.assertEqual(1, len(self.progress(owner_dm)), '主人私聊任务要提醒，且只提醒一次')
        parent = self.new_task(owner=True)
        child = self.e.task(owner=False, scope=str(self.scope), thing='子任务', brief='b', repo=str(self.e.repo),
                            tree={'parent': parent['id']}, origin=dict(parent['origin']))
        self.t.make_worktree(child); child = self.t.load(child['id'])
        self.assertTrue(self.t.sandbox(child), self.t.box_why(child))
        self.assertEqual(1, len(self.progress(child)), '负责人替主人私聊拆出的子任务照常提醒一次')
        plain = self.e.task(owner=True, scope=str(self.scope), thing='无来源', brief='b', repo=str(self.e.repo), origin={})
        self.t.make_worktree(plain); plain = self.t.load(plain['id'])
        self.assertTrue(self.t.sandbox(plain), self.t.box_why(plain))
        self.assertEqual(1, len(self.progress(plain)), '没写来源的老记录和测试任务照旧提醒一次')
        owner_sc = self.new_sched(91, 'proj#S91', {'owner': True, 'private': True, 'name': '小王',
                                                  'origin': {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'key': 'p2p:oc_p'}})
        self.assertTrue(self.t.sandbox(owner_sc), self.t.box_why(owner_sc)); self.t.sandbox(owner_sc)
        self.assertEqual(1, len(self.progress(owner_sc)), '主人私聊建的定时任务照常去重提醒一次')
        plain_sc = self.e.task(owner=False, schedule='proj#S9', scope=str(self.scope), thing='定时-无来源', brief='b', repo=str(self.e.repo), origin={})
        self.t.make_worktree(plain_sc); plain_sc = self.t.load(plain_sc['id'])
        self.assertTrue(self.t.sandbox(plain_sc), self.t.box_why(plain_sc))
        self.assertEqual(1, len(self.progress(plain_sc)), '无来源的定时任务照旧提醒一次')
        group_sc = self.new_sched(92, 'proj#S92', {'owner': True, 'private': False, 'name': '小王',
                                                  'origin': {'channel': 'feishu', 'chat_id': 'oc_g', 'chat_type': 'group', 'key': 'grp:oc_g'}})
        self.assertTrue(self.t.sandbox(group_sc), self.t.box_why(group_sc))
        self.assertEqual([], self.progress(group_sc), '群聊里建的定时任务不广播宿主私密目录')
        mate_sc = self.new_sched(93, 'proj#S93', {'owner': False, 'private': True, 'name': '同事甲',
                                                 'origin': {'channel': 'feishu', 'chat_id': 'oc_mate', 'chat_type': 'p2p', 'key': 'p2p:oc_mate'}})
        self.assertTrue(self.t.sandbox(mate_sc), self.t.box_why(mate_sc))
        self.assertEqual([], self.progress(mate_sc), '同事私聊建的定时任务不广播宿主私密目录')
        mate_child = self.e.task(owner=False, scope=str(self.scope), thing='同事私聊子任务', brief='b', repo=str(self.e.repo),
                                 tree={'parent': parent['id']}, origin={'channel': 'feishu', 'chat_id': 'oc_mate', 'chat_type': 'p2p', 'key': 'p2p:oc_mate', 'message_id': 'om_mate'})
        self.t.make_worktree(mate_child); mate_child = self.t.load(mate_child['id'])
        self.assertTrue(self.t.sandbox(mate_child), self.t.box_why(mate_child))
        self.assertEqual([], self.progress(mate_child), '子任务来源明确指向另一条同事私聊时不随主人私聊根任务提醒')
        hop = self.e.base / 'link-ptool'; hop.mkdir()
        (hop / 'ptool').symlink_to(self.h / '.ssh' / 'tools' / 'bin' / 'ptool')   # 中间软链：链名不在私密目录里，落点在
        hopbin = self.e.base / 'path-ptool-hop'; hopbin.mkdir()
        (hopbin / 'ptool').symlink_to(hop / 'ptool')
        os.environ['PATH'] = f'{hopbin}:{os.environ["PATH"]}'
        group = self.new_task(owner=True, chat='oc_g', chat_type='group')
        self.assertTrue(self.t.sandbox(group), self.t.box_why(group))
        self.assertEqual([], self.progress(group), '群聊任务不广播宿主私密目录')
        mate_dm = self.new_task(owner=False, chat='oc_mate', chat_type='p2p')
        self.assertTrue(self.t.sandbox(mate_dm), self.t.box_why(mate_dm))
        self.assertEqual([], self.progress(mate_dm), '非主人同事私聊不广播宿主私密目录')
        dec = [d for d in self.e.decisions() if d.get('kind') == '沙箱不放回' and str(d.get('path')) == str(hop / 'ptool')]
        self.assertTrue(dec, '_keep_links 压掉的中间软链也要记决策日志：' + json.dumps(self.e.decisions(), ensure_ascii=False)[:600])
        chat_only = self.e.task(owner=False, scope=str(self.scope), thing='只有聊天号', brief='b', repo=str(self.e.repo),
                                origin={'channel': 'feishu', 'chat_id': 'oc_mate2', 'message_id': 'om_x2'})
        chat_only = self.t.update(chat_only['id'], origin={'channel': 'feishu', 'chat_id': 'oc_mate2', 'message_id': 'om_x2'})
        self.t.make_worktree(chat_only); chat_only = self.t.load(chat_only['id'])
        self.assertNotIn('chat_type', chat_only['origin'], '造的是只有 chat_id、没写 chat_type 的老记录')
        self.assertTrue(self.t.sandbox(chat_only), self.t.box_why(chat_only))
        self.assertEqual([], self.progress(chat_only), '只有 chat_id 没有 chat_type 的非主人来源按群算，不广播宿主私密目录')

    def test_revoke_scopes_skips_missing_optional_files_but_reports_broken_symlink_and_corrupt_json(self):
        """A3：正常退场没有 scope-forced.json 时 left == [] 且真实 scope.json 被置 retired=True；断软链和坏 JSON 仍进 left。"""
        name = '只读仔'
        d = Path(self.t.members._scope_dir(self.t._me(), {'name': name}))
        d.mkdir(parents=True, exist_ok=True)
        real = d / 'scope.json'
        real.write_text(json.dumps({'tools': ['Read'], 'read': [], 'to': 'owner'}), encoding='utf-8')
        n, left = self.t.members.revoke_scopes(self.t._me(), name)
        self.assertEqual([], left, '没有 scope-forced.json 不算没作废：' + json.dumps(left, ensure_ascii=False))
        self.assertEqual(1, n)
        self.assertIs(True, json.loads(real.read_text(encoding='utf-8')).get('retired'))
        # 断软链：lexists 为真、读不了，进 left
        bad = Path(self.t.members._scope_dir(self.t._me(), {'name': '坏软链'}))
        bad.mkdir(parents=True, exist_ok=True)
        (bad / 'scope.json').symlink_to(bad / 'missing.json')
        n, left = self.t.members.revoke_scopes(self.t._me(), '坏软链')
        self.assertEqual(0, n)
        self.assertIn(str(bad / 'scope.json'), [p for p, _ in left], '断软链要进 left：' + json.dumps(left, ensure_ascii=False))
        # 坏 JSON：读不了、不动，进 left
        broken = Path(self.t.members._scope_dir(self.t._me(), {'name': '坏范围'}))
        broken.mkdir(parents=True, exist_ok=True)
        (broken / 'scope.json').write_text('{bad json', encoding='utf-8')
        n, left = self.t.members.revoke_scopes(self.t._me(), '坏范围')
        self.assertEqual(0, n)
        self.assertIn(str(broken / 'scope.json'), [p for p, _ in left], '坏 JSON 要进 left：' + json.dumps(left, ensure_ascii=False))
        self.assertIn('JSONDecodeError', ''.join(why for p, why in left if p == str(broken / 'scope.json')))


if __name__ == '__main__':
    unittest.main()
