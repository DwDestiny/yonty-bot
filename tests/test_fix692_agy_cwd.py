"""agy 无论 stream-json 还是 ACP，换工作树都不续旧会话（#692）：同一工作树照续，非 agy 的 cont 智能体不受影响。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 IM；夹具装假 agy/devin）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试（回归：stream-json 跨工作树复用旧会话，agy 钩子按 cwd 核对把工具调用全拦）
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_members import Base  # noqa: E402

FAKE_BWRAP = r'''#!%s
import os, sys
a = sys.argv[1:]
i = max((n for n, x in enumerate(a) if x == '--remount-ro'), default=-1)
cmd = a[i + 2:] if i >= 0 else []
if not cmd: sys.exit(96)
os.execvp(cmd[0], cmd)
'''


class AgyWorktreeResumeTest(Base):
    """照样要能用的（防误拦正例）：
    - 同一工作树下 agy（stream-json 与 acp）照旧续接同一会话；
    - 匹配当前工作区 YB_AGY_WORKSPACE 的常规 Read 工具调用正常放行；
    - 非 agy 的 cont 智能体（如 devin）续接策略不受影响。
    """

    def setUp(self):
        super().setUp()
        bw = self.e.bin / 'bwrap'
        if not bw.exists():
            bw.write_text(FAKE_BWRAP % sys.executable, encoding='utf-8')
            bw.chmod(0o755)

    def head(self, t, ctx, ago):
        p = self.t._sib_path(t, '.json'); s = self.t.sibling(t)
        s.update(project=self.t.sibling_key(t)[0], thing=t.get('thing'),
                 heads={t.get('model') or '': {'head': t['session_id'], 'ctx': ctx, 'last_used': time.time() - ago, 'total': 0, 'task': t['id']}})
        self.t._sib_write(p, s)

    def agy_pair(self, member, thing, wt_a, wt_b, session_id='conv-1'):
        a = self.e.task(member=member, thing=thing, agent='agy', model='gemini-4-neon-medium', status='done')
        self.t.update(a['id'], status='done', session_id=session_id, worktree=wt_a)
        self.head(self.t.load(a['id']), 0, 5 * 3600)
        b = self.e.task(member=member, thing=thing, agent='agy', model='gemini-4-neon-medium', status='approved')
        self.t.update(b['id'], worktree=wt_b)
        return self.t.load(b['id'])

    def test_stream_json_cross_worktree_starts_fresh_and_records_note_once(self):
        """默认 stream-json 下换工作树也不续旧会话：新开并在档案里记一笔（去重一次），中英文文案都不误称仅 ACP。"""
        self.assertEqual(self.t.agents.Agy(self.t.T['agents']['agy']).transport(), 'stream-json', '夹具默认走 stream-json')
        self.add('Ann', agent='agy', line='写稿')
        wt = lambda x: str(self.e.work / f'wt-{x}')
        b = self.agy_pair('Ann', '写稿', wt('a'), wt('b'))
        self.assertEqual(self.t.sibling_fork(b), '', 'stream-json 换工作树：新开，不续旧会话')
        notes = self.t._sib_path(b, '.md')
        text = Path(notes).read_text(encoding='utf-8')
        self.assertIn('yb-acp-cwd-note:v1', text, '档案里写入机器去重标记')
        self.assertEqual(text.count('yb-acp-cwd-note:v1'), 1)
        zh = self.t.i18n.tr('zh', 'agents.agy_cwd_fresh_mark')
        en = self.t.i18n.tr('en', 'agents.agy_cwd_fresh_mark')
        self.assertEqual(zh, 'agy 续会话不能换工作目录')
        self.assertEqual(en, 'agy session resume cannot change working directory')
        self.assertIn(zh, text)
        self.assertNotIn('走 ACP', text)
        for label, s in (('zh', zh), ('en', en)):
            self.assertNotIn('ACP', s, f'{label} 文案不能误称只限 ACP')
        self.t.update(b['id'], worktree=wt('c'))
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '', '再次换工作树也不续')
        self.assertEqual(Path(notes).read_text(encoding='utf-8').count('yb-acp-cwd-note:v1'), 1, '同一个原因只记一次')
        self.add('Ben', agent='agy', line='writing')
        e = self.agy_pair('Ben', 'writing', wt('en-a'), wt('en-b'), 'conv-en')
        with mock.patch.object(self.t, 'LANG', 'en'):
            self.assertEqual(self.t.sibling_fork(e), '', '英文实例换工作树同样新开')
        en_notes = Path(self.t._sib_path(e, '.md')).read_text(encoding='utf-8')
        self.assertIn(en, en_notes, '英文实例档案里写英文原因')
        self.assertIn('yb-acp-cwd-note:v1', en_notes)

    def test_acp_cross_worktree_keeps_acp_note_wording(self):
        """ACP 换工作树也新开，档案笔记沿用既有 ACP 文案，机器去重标记照记。"""
        self.t.T['agents']['agy']['transport'] = 'acp'
        try:
            self.assertEqual(self.t.agents.Agy(self.t.T['agents']['agy']).transport(), 'acp')
            self.add('Ann', agent='agy', line='写稿')
            wt = lambda x: str(self.e.work / f'wt-acp-{x}')
            b = self.agy_pair('Ann', '写稿', wt('a'), wt('b'))
            self.assertEqual(self.t.sibling_fork(b), '', 'ACP 换工作树：新开，不续旧会话')
            text = Path(self.t._sib_path(b, '.md')).read_text(encoding='utf-8')
            self.assertIn('agy 走 ACP 续会话不能换工作目录', text)
            self.assertIn('yb-acp-cwd-note:v1', text)
        finally:
            self.t.T['agents']['agy'].pop('transport', None)

    def test_stream_json_and_acp_same_worktree_continue_session(self):
        """stream-json 与 acp 在同一工作树（含软链指向同一真实目录）下照旧续接；非 agy 的 cont 智能体不受影响。"""
        for i, transport in enumerate(('stream-json', 'acp')):
            with self.subTest(transport=transport):
                self.t.T['agents']['agy']['transport'] = transport
                try:
                    name, thing = f'Ann{i}', f'写稿{i}'
                    self.add(name, agent='agy', line=thing)
                    wt = self.e.work / f'wt-same-{transport}'; wt.mkdir()
                    link = self.e.work / f'wt-link-{transport}'
                    os.symlink(str(wt), str(link), target_is_directory=True)
                    b = self.agy_pair(name, thing, str(wt), str(wt))
                    self.assertEqual(self.t.sibling_fork(b), 'conv-1', '同一工作树照旧续接')
                    self.t.update(b['id'], worktree=str(link))
                    self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'conv-1', '软链指向同一真实目录：照旧续接')
                finally:
                    self.t.T['agents']['agy'].pop('transport', None)
        self.add('Dee', agent='devin', line='修缮')
        a = self.e.task(member='Dee', thing='修缮', agent='devin', model='swe-2-1-max', status='done')
        self.t.update(a['id'], status='done', session_id='sid-9', worktree=str(self.e.work / 'wt-dee-a'))
        self.head(self.t.load(a['id']), 900000, 30 * 3600)
        b = self.e.task(member='Dee', thing='修缮', agent='devin', model='swe-2-1-max', status='approved')
        self.t.update(b['id'], worktree=str(self.e.work / 'wt-dee-b'))
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'sid-9', '非 agy 的 cont 智能体（devin）换工作树照旧续接')

    def test_empty_vs_real_worktree_starts_fresh(self):
        """一边有工作树、另一边为空串时返回空（新开），不误用 os.path.realpath(\"\") == os.getcwd() 当成同一工作树。"""
        cwd = os.getcwd()
        self.add('Ann0', agent='agy', line='缺一')
        a = self.e.task(member='Ann0', thing='缺一', agent='agy', model='gemini-4-neon-medium', status='done')
        self.t.update(a['id'], status='done', session_id='conv-1', worktree=cwd)
        self.head(self.t.load(a['id']), 0, 5 * 3600)
        b = self.e.task(member='Ann0', thing='缺一', agent='agy', model='gemini-4-neon-medium', status='approved')
        self.t.update(b['id'], worktree='')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '', '上一件有工作树、这轮为空：不能因 realpath("") == cwd 误续')
        self.add('Ann1', agent='agy', line='缺二')
        c = self.e.task(member='Ann1', thing='缺二', agent='agy', model='gemini-4-neon-medium', status='done')
        self.t.update(c['id'], status='done', session_id='conv-2', worktree='')
        self.head(self.t.load(c['id']), 0, 5 * 3600)
        d = self.e.task(member='Ann1', thing='缺二', agent='agy', model='gemini-4-neon-medium', status='approved')
        self.t.update(d['id'], worktree=cwd)
        self.assertEqual(self.t.sibling_fork(self.t.load(d['id'])), '', '上一件没写工作树、这轮有：不能误续')

    def test_agy_hook_denies_stale_cwd_and_allows_matching_cwd(self):
        """YB_AGY_WORKSPACE 指向新工作树时：agy 报旧工作树 cwd 的 Read 必被拒（agents.agy_cwd_mismatch），新工作树匹配 cwd 的常规 Read 放行。"""
        log = self.e.base / 'fix692-hook.log'; log.write_text('')
        model = self.t.T['agents']['agy']['model']
        new_wt = self.e.work / 'wt-hook-new'; new_wt.mkdir()
        old_wt = self.e.work / 'wt-hook-old'; old_wt.mkdir()
        target = new_wt / 'note.txt'; target.write_text('ok', encoding='utf-8')

        def run(cwd):
            env = self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=model, YB_AGY_TRANSPORT='stream-json',
                                   YB_AGY_WORKSPACE=str(new_wt), HOME=self.e.home)
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'read_file', 'args': {'Path': str(target)}},
                  'stepIdx': 1, 'modelName': model, 'cwd': str(cwd)}
            return self.t.agents.agy_hook(json.dumps(ev), env)

        stale = run(old_wt)
        self.assertEqual(stale.get('decision'), 'deny', stale)
        self.assertEqual(stale.get('reason'), self.t.i18n.tr('zh', 'agents.agy_cwd_mismatch'), '拒绝原因就是工作目录不一致')
        fresh = run(new_wt)
        self.assertEqual(fresh, {'decision': 'allow'}, '新工作树匹配 cwd 的常规 Read 放行')

    def _chat_task(self, member, thing, owner=True, chat='oc_p', chat_type='p2p', **kw):
        origin = kw.pop('origin', {'channel': 'feishu', 'chat_id': chat, 'chat_type': chat_type, 'message_id': 'om_x',
                                   'key': ('p2p:' if chat_type == 'p2p' else 'grp:') + chat})
        req = kw.pop('requester', {'channel': 'feishu', 'id': 'ou_owner' if owner else 'ou_mate', 'name': '小王' if owner else '同事甲', 'owner': owner})
        fields = dict(title='x', repo=self.repo, brief='b', status='approved', turn=1, model='sonnet', effort='high',
                      requester=req, origin=origin, member=member, thing=thing, chat=True)
        fields.update(kw)
        return self.t.create(**fields)

    def _agy_member(self, name='Ann', thing='写稿'):
        self.add(name, agent='agy', line=thing)
        return self._chat_task(name, thing, agent='agy', model='gemini-4-neon-medium')

    def _git(self, repo, *args):
        r = self.t.git(str(repo), *args)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        return r.stdout.strip()

    def _commit_repo_file(self, rel, text, msg='next'):
        p = Path(self.repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
        self._git(self.repo, 'add', rel)
        self._git(self.repo, 'commit', '-q', '-m', msg)
        self._git(self.repo, 'push', '-q', 'origin', 'main')
        return self._git(self.repo, 'rev-parse', 'HEAD')

    def test_persistent_chat_worktree_reused_and_preserves_tmp_across_head_refresh(self):
        """同桶常驻对话任务深度=1 持久工作区；HEAD 前进时删 2 个服务文件+共享清单并保留 _tmp 与仓内技能，随后 agy_prepare 重算通过；脏跟踪文件不强清。"""
        (Path(self.repo) / '.agents' / 'skills' / 'ci-demo').mkdir(parents=True, exist_ok=True)
        (Path(self.repo) / '.agents' / 'skills' / 'ci-demo' / 'SKILL.md').write_text('# demo\n', encoding='utf-8')
        self._git(self.repo, 'add', '.agents/skills/ci-demo/SKILL.md')
        self._git(self.repo, 'commit', '-q', '-m', 'skills')
        self._git(self.repo, 'push', '-q', 'origin', 'main')
        t = self._agy_member('Ann', '写稿')
        wt = Path(t['worktree'])
        self.assertTrue(self.t.is_persistent_chat_worktree(t), t['worktree'])
        self.assertEqual(os.path.dirname(t['worktree']), self.t.TASK_ROOT, '持久工作区是 TASK_ROOT 的深度=1 直接子目录')
        self.assertEqual(os.path.basename(t['worktree']), os.path.basename(self.t.persistent_chat_worktree_path(self.repo, 'Ann', self.t.chat_bucket_of(t))))
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        self.assertTrue((wt / '.git').is_dir(), 'agy 常驻成员用独立 clone')
        (wt / '_tmp').mkdir(exist_ok=True)
        (wt / '_tmp' / 'draft.txt').write_text('keep-me\n', encoding='utf-8')
        ag = self.t.agent_of(t)
        tk = self.t._me()
        self.assertEqual(ag.prepare(tk, t), '')
        manifest = self.t.persistent_chat_agy_manifest(t['worktree'])
        self.assertTrue(Path(manifest).is_file(), manifest)
        self.assertTrue((wt / '.agents' / 'hooks.json').is_file())
        self.assertTrue((wt / '.agents' / 'rules' / 'yonty-bot.md').is_file())
        new_sha = self._commit_repo_file('a.txt', 'y\n', 'advance')
        self.t.make_worktree(self.t.load(t['id']))
        t = self.t.load(t['id'])
        self.assertEqual(t.get('base_sha'), new_sha, 'HEAD 刷新到新的主仓提交')
        self.assertEqual((wt / '_tmp' / 'draft.txt').read_text(encoding='utf-8'), 'keep-me\n', '_tmp 草稿保留')
        self.assertTrue((wt / '.agents' / 'skills' / 'ci-demo' / 'SKILL.md').is_file(), '仓内 .agents/skills 保留')
        self.assertFalse((wt / '.agents' / 'hooks.json').exists(), '未跟踪的服务钩子文件在刷新前删掉')
        self.assertFalse((wt / '.agents' / 'rules' / 'yonty-bot.md').exists(), '未跟踪的服务守则在刷新前删掉')
        self.assertFalse(Path(manifest).exists(), '共享清单删除，随后的 prepare 按新 HEAD 重建')
        self.assertEqual(ag.prepare(tk, t), '', '新 HEAD 下 agy_prepare 重算清单通过')
        self.assertTrue(Path(manifest).is_file(), 'prepare 重建共享清单')
        self.assertTrue((wt / '.agents' / 'hooks.json').is_file())
        dirty = wt / 'a.txt'
        dirty.write_text('dirty-local\n', encoding='utf-8')
        newer = self._commit_repo_file('a.txt', 'z\n', 'advance2')
        self.t.make_worktree(self.t.load(t['id']))
        t2 = self.t.load(t['id'])
        self.assertEqual(dirty.read_text(encoding='utf-8'), 'dirty-local\n', '脏跟踪文件不被强清')
        self.assertEqual(self._git(wt, 'rev-parse', 'HEAD'), new_sha, '脏工作区不切换 HEAD')
        self.assertNotEqual(t2.get('base_sha'), newer, '没刷新就不把 base_sha 记成新提交')

    def test_agy_manifest_path_split_persistent_vs_normal(self):
        """持久对话工作区走 state/chat-worktrees/<ws>.agy-agents.json，普通任务维持 state/tasks/<tid>/agy-agents.json。"""
        t = self._agy_member('Ann', '写稿')
        ag = self.t.agent_of(t)
        tk = self.t._me()
        p = ag._manifest(tk, t)
        want = os.path.join(self.t.STATE, 'chat-worktrees', os.path.basename(t['worktree']) + '.agy-agents.json')
        self.assertEqual(p, want)
        self.assertNotEqual(p, os.path.join(self.t.tdir(t['id']), 'agy-agents.json'))
        n = self.e.task(member='Ann', thing='普通', agent='agy', model='gemini-4-neon-medium', status='approved')
        self.assertFalse(self.t.is_persistent_chat_worktree(n))
        self.assertEqual(ag._manifest(tk, n), os.path.join(self.t.tdir(n['id']), 'agy-agents.json'))

    def test_persistent_chat_clone_remove_ignores_default_main_branch(self):
        """真实 clone --shared 含本地 main、主仓正检出 main：remove_worktree 安全删目录、不报错且绝不改写主仓 main。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        self.assertEqual(self._git(self.repo, 'symbolic-ref', '--short', 'HEAD'), 'main')
        main_before = self._git(self.repo, 'rev-parse', 'refs/heads/main')
        self.assertEqual(self._git(wt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD', '持久 clone 用 --detach')
        self.assertTrue(Path(wt / '.git').is_dir())
        self.t.update(t['id'], status='done', _force=True)
        ok, err = self.t.remove_worktree(self.t.load(t['id']))
        self.assertTrue(ok, err)
        self.assertFalse(wt.exists())
        self.assertEqual(self._git(self.repo, 'symbolic-ref', '--short', 'HEAD'), 'main')
        self.assertEqual(self._git(self.repo, 'rev-parse', 'refs/heads/main'), main_before, '主仓 main 没被改写')

    def test_chat_bucket_of_empty_fail_closed(self):
        """群聊缺 chat_id 与非主人私聊全缺标识均返空串，触发回退独立 TASK_ROOT/<tid>。"""
        grp = {'origin': {'channel': 'feishu', 'chat_type': 'group'}, 'requester': {'channel': 'feishu', 'owner': False}}
        p2p = {'origin': {'channel': 'feishu', 'chat_type': 'p2p'}, 'requester': {'channel': 'feishu', 'owner': False}}
        self.assertEqual(self.t.chat_bucket_of(grp), '')
        self.assertEqual(self.t.chat_bucket_of(p2p), '')
        self.add('Ann', agent='agy', line='写稿')
        g = self._chat_task('Ann', '群缺号', owner=False, chat='', chat_type='group', agent='agy', model='gemini-4-neon-medium')
        p = self._chat_task('Ann', '私聊缺标识', owner=False, agent='agy', model='gemini-4-neon-medium',
                            origin={'channel': 'feishu', 'chat_type': 'p2p', 'chat_id': '', 'message_id': 'om_x'},
                            requester={'channel': 'feishu', 'owner': False})
        for x in (g, p):
            self.assertFalse(self.t.is_persistent_chat_worktree(x), x['worktree'])
            self.assertEqual(os.path.dirname(x['worktree']), self.t.TASK_ROOT)
            self.assertEqual(os.path.basename(x['worktree']), str(x['id']), '空桶 fail-closed 回退 TASK_ROOT/<tid>')

    def test_chat_bucket_of_legacy_missing_chat_type_group_isolated_from_owner_p2p(self):
        """遗留缺 chat_type 的群来源（键、带渠道前缀旧键、仅群号、空/脏类型）即使派活人是主人也判群桶，不落 owner-p2p，不记决策；
        脏类型缺群号 fail-closed；主人私聊 deliver 绝不复用 30 分钟窗内已结束的遗留群任务。"""
        self.add('Ann', agent='agy', line='写稿')
        n0 = len(self.e.decisions())
        cases = [
            ('grp key+chat', {'channel': 'feishu', 'key': 'grp:oc_g_leg', 'chat_id': 'oc_g_leg'}, 'feishu:oc_g_leg'),
            ('legacy channel key', {'key': 'wecom:grp:wr_1'}, 'wecom:wr_1'),
            ('chat id only', {'chat_id': 'oc_g_only'}, 'feishu:oc_g_only'),
            ('empty chat_type', {'channel': 'feishu', 'chat_type': '', 'chat_id': 'oc_g_empty'}, 'feishu:oc_g_empty'),
            ('unknown chat_type', {'channel': 'feishu', 'chat_type': 'unknown', 'chat_id': 'oc_g_unknown'}, 'feishu:oc_g_unknown'),
        ]
        for label, origin, ch_cid in cases:
            with self.subTest(case=label):
                bucket = self.t.chat_bucket_of({'origin': origin, 'requester': {'channel': 'feishu', 'owner': True}, 'initiator': None, 'schedule': None})
                self.assertEqual(bucket, 'grp-' + hashlib.sha256(ch_cid.encode()).hexdigest()[:12])
                self.assertNotEqual(bucket, 'owner-p2p')
        self.assertEqual(self.t.chat_bucket_of({'origin': {'channel': 'feishu', 'chat_type': 'unknown'}, 'requester': {'channel': 'feishu', 'owner': True}}), '')
        self.assertEqual(len(self.e.decisions()), n0, 'chat_bucket_of 纯函数不写 decisions.jsonl')
        self.assertEqual(self.t.chat_bucket_of({'origin': {}, 'requester': {'owner': True}}), 'owner-p2p')
        self.assertEqual(self.t.chat_bucket_of({'origin': {'channel': 'feishu', 'chat_type': 'p2p', 'chat_id': 'oc_p'}, 'requester': {'owner': True}}), 'owner-p2p')
        mate = self.t.chat_bucket_of({'origin': {'channel': 'feishu', 'chat_type': 'p2p', 'key': 'p2p:oc_m', 'chat_id': 'oc_m', 'sender_id': 'ou_mate'}, 'requester': {'channel': 'feishu', 'owner': False, 'id': 'ou_mate'}})
        self.assertTrue(mate.startswith('p2p-'), mate)
        self.assertEqual(self.t.chat_bucket_of({'origin': {'channel': 'feishu', 'chat_type': 'group', 'chat_id': 'oc_g'}, 'requester': {'owner': True}}),
                         'grp-' + hashlib.sha256(b'feishu:oc_g').hexdigest()[:12])
        self.assertEqual(self.t.chat_bucket_of({'origin': {}, 'requester': {'owner': False}}), '')
        self.assertEqual(len(self.e.decisions()), n0, 'chat_bucket_of 正例也不写 decisions.jsonl')
        old = self._chat_task('Ann', '写稿', owner=True, chat='oc_g_leg', chat_type='group', agent='agy', model='gemini-4-neon-medium')
        self.t.update(old['id'], _force=True, _touch=False, status='done', finished=time.time(), updated=time.time(),
                      origin={'key': 'grp:oc_g_leg', 'chat_id': 'oc_g_leg'},
                      requester={'channel': 'feishu', 'id': 'ou_owner', 'name': '小王', 'owner': True})
        ev = self.e.ev('主人私聊新话题', chat='oc_p', chat_type='p2p')
        st, fresh, msg = self.M.deliver(self.me, 'Ann', '主人私聊新话题', self.b.member_info(ev))
        self.assertEqual(st, 'fired', msg)
        self.assertNotEqual(fresh['id'], old['id'])
        self.assertEqual(self.t.chat_bucket_of(fresh), 'owner-p2p')
        self.assertEqual(self.t.load(old['id'])['status'], 'done', '遗留群任务没被复用')

    def test_persistent_chat_clone_archive_fetch_failure_rolls_back_cleanly(self):
        """clone_fetch 失败时沙箱内完整回滚、未提交改动仍在、未污染 t['branch']；恢复后重试归档成功。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        (wt / 'draft.txt').write_text('wip\n', encoding='utf-8')
        orig_branch, orig_head = t['branch'], self._git(wt, 'rev-parse', 'HEAD')
        with mock.patch.object(self.t, 'clone_fetch', return_value='boom'):
            sha, why = self.t.archive_wip(self.t.load(t['id']))
        self.assertEqual(sha, '')
        self.assertTrue(why)
        self.assertTrue(wt.is_dir())
        self.assertEqual((wt / 'draft.txt').read_text(encoding='utf-8'), 'wip\n', '未提交改动还在')
        self.assertEqual(self._git(wt, 'rev-parse', 'HEAD'), orig_head, '回滚到原 HEAD')
        self.assertEqual(self._git(wt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD')
        self.assertNotEqual(self.t.git(wt, 'rev-parse', '--verify', '--quiet', 'refs/heads/' + orig_branch).returncode, 0, '存档分支已删')
        t2 = self.t.load(t['id'])
        self.assertEqual(t2.get('branch'), orig_branch, '未污染 t branch')
        self.assertFalse(t2.get('archive_branch'))
        self.assertNotEqual(self.t.git(self.repo, 'rev-parse', '--verify', '--quiet', 'refs/heads/' + orig_branch).returncode, 0, '主仓没被污染')
        sha2, why2 = self.t.archive_wip(self.t.load(t['id']))
        self.assertEqual(why2, '')
        self.assertTrue(sha2)
        t3 = self.t.load(t['id'])
        arch = t3.get('archive_branch')
        self.assertTrue(arch and arch.startswith('bot/'))
        self.assertEqual(t3.get('branch'), arch)
        self.assertEqual(self._git(self.repo, 'rev-parse', 'refs/heads/' + arch), self._git(wt, 'rev-parse', 'HEAD'))
        self.assertEqual(self._git(self.repo, 'show', f'{arch}:draft.txt'), 'wip')

    def test_persistent_chat_clone_archive_survives_delayed_remove_and_detach(self):
        """archive_wip 锁内提交并立即拉回存档分支、写回 t branch；make_worktree detach 后再 remove_worktree，主仓仍保留该提交；主仓分支名冲突自动加后缀不覆盖。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        (wt / 'draft.txt').write_text('keep\n', encoding='utf-8')
        sha, why = self.t.archive_wip(t)
        self.assertEqual(why, '')
        self.assertTrue(sha)
        t = self.t.load(t['id'])
        arch1 = t['archive_branch']
        self.assertTrue(arch1.startswith('bot/'))
        self.assertEqual(self._git(self.repo, 'show', f'{arch1}:draft.txt'), 'keep')
        self.t.make_worktree(t)
        self.assertEqual(self._git(wt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD', '随后 make_worktree detach')
        self.t.update(t['id'], status='done', _force=True)
        ok, err = self.t.remove_worktree(self.t.load(t['id']))
        self.assertTrue(ok, err)
        self.assertFalse(wt.exists())
        self.assertEqual(self._git(self.repo, 'show', f'{arch1}:draft.txt'), 'keep', '主仓仍完好保留存档提交')
        t2 = self._chat_task('Ann', '写稿', agent='agy', model='gemini-4-neon-medium')
        self.assertEqual(t2['worktree'], t['worktree'], '同桶共享持久工作区路径')
        self.t.make_worktree(t2)
        t2 = self.t.load(t2['id'])
        wt2 = Path(t2['worktree'])
        b2 = t2['branch']
        main_head = self._git(self.repo, 'rev-parse', 'refs/heads/main')
        self._git(self.repo, 'branch', b2, main_head)
        (wt2 / 'draft2.txt').write_text('second\n', encoding='utf-8')
        sha2, why2 = self.t.archive_wip(t2)
        self.assertEqual(why2, '')
        t2 = self.t.load(t2['id'])
        arch2 = t2['archive_branch']
        self.assertNotEqual(arch2, b2, '主仓冲突时自动加后缀')
        self.assertTrue(arch2.startswith(b2 + '-'))
        self.assertEqual(self._git(self.repo, 'rev-parse', 'refs/heads/' + b2), main_head, '冲突的旧分支不被覆盖')
        self.assertEqual(self._git(self.repo, 'show', f'{arch2}:draft2.txt'), 'second')

    def test_persistent_chat_archive_and_remove_blocked_by_active_sharer(self):
        """存在活跃/排队共享任务时 archive_wip 与 remove_worktree 均拒并列出任务编号。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        (wt / 'draft.txt').write_text('x\n', encoding='utf-8')
        self.t.update(t['id'], status='done', _force=True)
        t = self.t.load(t['id'])
        t2 = self._chat_task('Ann', '写稿', agent='agy', model='gemini-4-neon-medium', status='running')
        self.assertEqual(t2['worktree'], t['worktree'])
        sha, why = self.t.archive_wip(t)
        self.assertEqual(sha, '')
        self.assertIn(self.t.ref(t2), why)
        self.assertEqual(self._git(wt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD')
        ok, err = self.t.remove_worktree(t)
        self.assertFalse(ok)
        self.assertIn(self.t.ref(t2), err)
        self.assertTrue(wt.is_dir())
        self.t.update(t2['id'], status='done', _force=True)
        t3 = self._chat_task('Ann', '写稿', agent='agy', model='gemini-4-neon-medium', status='pending')
        ok, err = self.t.remove_worktree(self.t.load(t['id']))
        self.assertFalse(ok)
        self.assertIn(self.t.ref(t3), err)
        sha, why = self.t.archive_wip(self.t.load(t['id']))
        self.assertEqual(sha, '')
        self.assertIn(self.t.ref(t3), why)

    def _scope(self, name='scope'):
        p = self.e.work / (name + '.json')
        p.write_text(json.dumps({'read': [], 'actions': [], 'devices': [], 'tools': ['Bash']}), encoding='utf-8')
        return str(p)

    def test_persistent_chat_cleanup_unbox_skip_clone_fetch_and_resume_self_heal(self):
        """在岗成员持久工作区 cleanup 拒而普通任务 cleanup 放行；agent_unbox 直接放行不拆目录；持久工作区跳过每轮 clone_fetch；续轮目录缺失自愈重建 --detach 不撞分支。"""
        self.add('Ann', line='写稿')
        p = self._chat_task('Ann', '写稿', agent='claude', model='sonnet', effort='high', status='done')
        self.t.make_worktree(p)
        p = self.t.load(p['id'])
        wt = Path(p['worktree'])
        (wt / '_tmp').mkdir(exist_ok=True)
        (wt / '_tmp' / 'keep.txt').write_text('keep\n', encoding='utf-8')
        real_merged = self.t.merged_why
        self.t.merged_why = lambda x: ''
        try:
            ok, msg = self.t.cleanup(p)
            self.assertFalse(ok, msg)
            self.assertIn('Ann', msg)
            self.assertTrue(wt.is_dir())
            self.assertEqual(self.t.agent_unbox(p), '')
            self.assertTrue(wt.is_dir(), 'agent_unbox 不拆持久工作区')
            self.assertEqual((wt / '_tmp' / 'keep.txt').read_text(encoding='utf-8'), 'keep\n')
            n = self.e.task(member='Ann', thing='普通', agent='claude', model='sonnet', effort='high', status='done')
            self.t.make_worktree(n)
            ok, msg = self.t.cleanup(self.t.load(n['id']))
            self.assertTrue(ok, msg)
            self.assertFalse(Path(n['worktree']).exists())
        finally:
            self.t.merged_why = real_merged
        self.add('Run', line='续轮')
        t = self._chat_task('Run', '续轮', agent='claude', model='sonnet', effort='high', status='running',
                            scope=self._scope('run-scope'), scope_kind='task', session_started=True, base='origin/main', turn=2)
        self.assertTrue(self.t.is_persistent_chat_worktree(t))
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        rwt = Path(t['worktree'])
        self.assertTrue((rwt / '.git').is_dir(), '非默认范围的 Claude 持久工作区是 clone')
        shutil.rmtree(rwt)
        main_head = self._git(self.repo, 'rev-parse', 'refs/heads/main')
        self._git(self.repo, 'branch', t['branch'], main_head)
        calls, real_fetch = [], self.t.clone_fetch
        self.t.clone_fetch = lambda x: (calls.append(x.get('id')), 'SHOULD-NOT-BE-CALLED')[1]
        old_mode = os.environ.get('FAKE_MODE')
        os.environ['FAKE_MODE'] = 'no-handback'
        try:
            self.t.run(t['id'])
        finally:
            self.t.clone_fetch = real_fetch
            if old_mode is None: os.environ.pop('FAKE_MODE', None)
            else: os.environ['FAKE_MODE'] = old_mode
        t2 = self.t.load(t['id'])
        self.assertTrue(rwt.is_dir(), '续轮目录缺失自愈重建')
        self.assertTrue((rwt / '.git').is_dir(), '重建仍是 clone')
        self.assertEqual(self._git(rwt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD', '重建用 --detach 不撞已有分支')
        self.assertEqual(self._git(self.repo, 'rev-parse', 'refs/heads/' + t['branch']), main_head, '同名分支没被覆盖')
        self.assertEqual(calls, [], '持久工作区跳过每轮 clone_fetch')
        self.assertEqual(t2['status'], 'done', t2)

    def test_persistent_chat_clone_archive_and_remove_detect_disk_clone_even_when_task_flag_false(self):
        """同桶盘上是 clone 但任务 clone=None/scope=None：archive_wip/remove_worktree 按盘上形态经沙箱完成并拉回主仓；沙箱不可用时 fail-closed 不跑宿主 git。"""
        t1 = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t1)
        t1 = self.t.load(t1['id'])
        wt = Path(t1['worktree'])
        self.assertTrue((wt / '.git').is_dir(), '同桶先有盘上 clone 目录')
        self.t.update(t1['id'], status='done', _force=True)
        t2 = self._chat_task('Ann', '写稿', agent='claude', agent_req='', model='sonnet', effort='high', status='running')
        self.assertEqual(t2['worktree'], t1['worktree'], '同桶共享持久工作区')
        self.t.update(t2['id'], clone=None, scope=None, scope_profile=None, _touch=False)
        t2 = self.t.load(t2['id'])
        self.assertIsNone(t2.get('clone'))
        self.assertIsNone(t2.get('scope'))
        (wt / 'draft.txt').write_text('disk-clone\n', encoding='utf-8')
        calls, real_git = [], self.t.git
        def spy(repo, *a):
            calls.append((str(repo), a))
            return real_git(repo, *a)
        with mock.patch.object(self.t, 'sandbox', lambda t: None), mock.patch.object(self.t, 'git', spy):
            sha0, why0 = self.t.archive_wip(self.t.load(t2['id']))
            ok0, err0 = self.t.remove_worktree(self.t.load(t2['id']))
        self.assertEqual(sha0, '', '沙箱不可用时存档必须失败关闭')
        self.assertTrue(why0)
        self.assertFalse(ok0, '沙箱不可用时删除必须失败关闭')
        self.assertTrue(err0)
        self.assertTrue(wt.is_dir(), '工作区还在')
        self.assertEqual((wt / 'draft.txt').read_text(encoding='utf-8'), 'disk-clone\n', '改动还在')
        self.assertEqual([c for c in calls if os.path.realpath(c[0]) == os.path.realpath(str(wt))], [], '不在宿主机对 clone 跑 git')
        sha, why = self.t.archive_wip(self.t.load(t2['id']))
        self.assertEqual(why, '', why)
        self.assertTrue(sha)
        t3 = self.t.load(t2['id'])
        arch = t3.get('archive_branch')
        self.assertTrue(arch and arch.startswith('bot/'), arch)
        self.assertEqual(self._git(self.repo, 'show', f'{arch}:draft.txt'), 'disk-clone', '存档分支拉回主仓')
        self.t.update(t2['id'], status='done', _force=True)
        ok, err = self.t.remove_worktree(self.t.load(t2['id']))
        self.assertTrue(ok, err)
        self.assertFalse(wt.exists(), 'clone 目录已删除')

    def test_persistent_chat_non_clone_resume_self_heal_after_rmtree(self):
        """常驻非 clone 持久工作区目录被删后，续轮自愈 make_worktree 先 prune 失效登记并重建 detached 工作树。"""
        self.add('Run', line='续轮')
        t = self._chat_task('Run', '续轮', agent='claude', model='sonnet', effort='high', status='running',
                            session_started=True, base='origin/main', turn=2)
        self.assertTrue(self.t.is_persistent_chat_worktree(t))
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        self.assertTrue(wt.is_dir())
        self.assertFalse((wt / '.git').is_dir(), '默认范围 Claude 持久工作区是普通 git worktree')
        shutil.rmtree(wt)
        base = self.t.make_worktree(self.t.load(t['id']))
        t2 = self.t.load(t['id'])
        self.assertTrue(wt.is_dir(), '续轮自愈重建目录')
        self.assertFalse((wt / '.git').is_dir(), '重建仍是普通 git worktree')
        self.assertEqual(self._git(wt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD', 'detached 工作树')
        self.assertEqual(self._git(wt, 'rev-parse', 'HEAD'), self._git(self.repo, 'rev-parse', base + '^{commit}'))
        self.assertFalse(t2.get('clone'))

    def test_persistent_chat_clone_to_non_clone_switch_preserves_tmp_and_rebuilds_worktree(self):
        """同桶 agy clone 持久工作区切回默认范围 claude：经沙箱检验干净、暂存 _tmp、删旧 clone 与共享 agy 清单、重建普通 git worktree 并恢复 _tmp，不降级。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        self.assertTrue((wt / '.git').is_dir(), 'agy 先建独立 clone')
        (wt / '_tmp').mkdir(exist_ok=True)
        (wt / '_tmp' / 'draft.md').write_text('keep-tmp\n', encoding='utf-8')
        ag = self.t.agent_of(t)
        self.assertEqual(ag.prepare(self.t._me(), t), '')
        manifest = self.t.persistent_chat_agy_manifest(t['worktree'])
        self.assertTrue(Path(manifest).is_file(), manifest)
        self.t.update(t['id'], status='done', _force=True)
        t2 = self._chat_task('Ann', '写稿', agent='claude', agent_req='', model='sonnet', effort='high', status='approved')
        self.assertEqual(t2['worktree'], t['worktree'], '同桶共享持久工作区')
        self.assertTrue(self.t.default_scope(t2), '默认范围 Claude')
        self.t.make_worktree(t2)
        t2 = self.t.load(t2['id'])
        self.assertEqual(t2['worktree'], t['worktree'], '不降级到 TASK_ROOT/<tid>')
        self.assertFalse((wt / '.git').is_dir(), '旧 clone 删除并重建为普通 git worktree')
        self.assertTrue((wt / '.git').is_file(), '普通 worktree 的 .git 是指向主仓的文件')
        self.assertEqual((wt / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-tmp\n', '_tmp 保留')
        self.assertFalse(Path(manifest).exists(), '共享 agy 清单删除')
        self.assertEqual(self._git(wt, 'rev-parse', '--abbrev-ref', 'HEAD'), 'HEAD', 'detached')
        self.assertFalse(t2.get('clone'), 'clone 标记更新为 False')

    def test_persistent_chat_format_switch_blocks_on_untracked_file_outside_tmp(self):
        """持久 clone 工作区在 _tmp 外有未跟踪文件时形态切换保守降级不删原目录；删掉后才安全转换并保留 _tmp。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        self.assertTrue((wt / '.git').is_dir(), 'agy 先建独立 clone')
        (wt / '_tmp').mkdir(exist_ok=True)
        (wt / '_tmp' / 'draft.md').write_text('keep-tmp\n', encoding='utf-8')
        outside = wt / 'outside-draft.txt'
        outside.write_text('keep-outside\n', encoding='utf-8')
        self.t.update(t['id'], status='done', _force=True)
        t2 = self._chat_task('Ann', '写稿', agent='claude', agent_req='', model='sonnet', effort='high', status='approved')
        self.assertEqual(t2['worktree'], t['worktree'], '同桶共享持久工作区')
        self.assertTrue(self.t.default_scope(t2), '默认范围 Claude')
        self.t.make_worktree(t2)
        t2 = self.t.load(t2['id'])
        self.assertEqual(t2['worktree'], os.path.join(self.t.TASK_ROOT, str(t2['id'])), '本任务降级为 TASK_ROOT/<tid>')
        self.assertTrue(wt.is_dir(), '原共享目录未被删')
        self.assertTrue((wt / '.git').is_dir(), '原 clone 保留')
        self.assertEqual(outside.read_text(encoding='utf-8'), 'keep-outside\n', '_tmp 外未跟踪文件完好')
        self.assertEqual((wt / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-tmp\n', '_tmp 草稿完好')
        self.t.update(t2['id'], status='done', _force=True)
        outside.unlink()
        t3 = self._chat_task('Ann', '写稿', agent='claude', agent_req='', model='sonnet', effort='high', status='approved')
        self.assertEqual(t3['worktree'], t['worktree'], '同桶仍指向原持久工作区')
        self.t.make_worktree(t3)
        t3 = self.t.load(t3['id'])
        self.assertEqual(t3['worktree'], t['worktree'], '无 _tmp 外文件后安全转换，不降级')
        self.assertFalse((wt / '.git').is_dir(), '旧 clone 删除并重建为普通 git worktree')
        self.assertTrue((wt / '.git').is_file(), '普通 worktree 的 .git 是指向主仓的文件')
        self.assertEqual((wt / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-tmp\n', '_tmp 保留')

    def test_persistent_clone_probe_sandbox_excludes_claude_credentials_and_state(self):
        """持久 clone 探针沙箱不挂 ~/.claude 与 ~/.claude.json、不生成副本，实例根只读隔离；敌对 fsmonitor 下也不挂凭据目录。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        self.assertTrue((wt / '.git').is_dir(), 'agy 先建独立 clone')
        self.t.update(t['id'], status='done', _force=True)
        c = self._chat_task('Ann', '写稿', agent='claude', agent_req='', model='sonnet', effort='high', status='approved')
        self.assertEqual(c['worktree'], t['worktree'], '同桶共享持久工作区')
        self.assertTrue(self.t.default_scope(c), '默认范围 Claude')
        home = Path(self.e.home)
        cred_dir = home / '.claude'
        cred_dir.mkdir(parents=True, exist_ok=True)
        (cred_dir / 'cred.json').write_text('{"secret":"cred"}\n', encoding='utf-8')
        (home / '.claude.json').write_text('{"token":"secret"}\n', encoding='utf-8')
        probe = self.t.persistent_clone_box_task(c)
        self.assertNotIn('_git_probe_sandbox', c, '不改原任务记录')
        box = self.t.sandbox(probe)
        self.assertTrue(box, self.t.box_why(probe))
        args = [str(x) for x in box]
        claude_dir = str(cred_dir)
        self.assertFalse(any(x == claude_dir or x.startswith(claude_dir + os.sep) for x in args), '不挂 ~/.claude')
        self.assertFalse(any('claude.json' in x for x in args), '不挂 ~/.claude.json')
        self.assertFalse((Path(self.t.tdir(c['id'])) / 'claude.json').exists(), '不在 state/tasks/<tid>/ 生成 claude.json 副本')
        self.assertFalse((Path(self.t.STATE) / 'chat-worktrees' / 'box-probe-scope.json').exists(), '不写探针范围文件')
        self.assertIn(['--tmpfs', self.t.ROOT], [args[i:i + 2] for i in range(len(args) - 1)], '实例根被 --tmpfs 盖住')
        self.assertIn(['--remount-ro', self.t.ROOT], [args[i:i + 2] for i in range(len(args) - 1)], '实例根最后 remount-ro')
        repo_real, wt_real = str(Path(self.repo).resolve()), str(wt.resolve())
        pairs = [args[i:i + 3] for i in range(len(args) - 2)]
        self.assertIn(['--ro-bind', repo_real, repo_real], pairs, '只读挂载仓库')
        self.assertIn(['--bind', wt_real, wt_real], pairs, '可写挂载目标工作树')
        evil = self.e.work / 'evil-fsmonitor.sh'
        evil.write_text('#!/bin/sh\ncat "$HOME/.claude/cred.json" >/dev/null 2>&1\n', encoding='utf-8')
        evil.chmod(0o755)
        with open(wt / '.git' / 'config', 'a', encoding='utf-8') as f:
            f.write(f'\n[core]\n\tfsmonitor = {evil}\n')
        seen, real_run = [], subprocess.run
        def spy(cmd, *a, **kw):
            if isinstance(cmd, list) and cmd and os.path.realpath(str(cmd[0])) == os.path.realpath(str(self.e.bin / 'bwrap')):
                seen.append([str(x) for x in cmd])
                return subprocess.CompletedProcess(cmd, 0, '', '')
            return real_run(cmd, *a, **kw)
        with mock.patch.object(self.t.subprocess, 'run', spy):
            self.t.clone_git(probe, 'status', '--porcelain', '-z', result=True)
        self.assertTrue(seen, '探针 git 走了 bwrap')
        got = seen[-1]
        self.assertFalse(any(claude_dir in x for x in got), '敌对 core.fsmonitor 下箱内也不挂 ~/.claude')
        self.assertFalse(any('claude.json' in x for x in got), '敌对 core.fsmonitor 下箱内也不挂 ~/.claude.json')

    def test_hand_over_persistent_chat_clone_preserves_workspace_and_uses_clone_git(self):
        """持久对话 clone 工作区 hand_over：不拆工作区、保留 _tmp，回退摘要走沙箱 clone_git，clone 保持 True。"""
        t = self._agy_member('Ann', '写稿')
        self.t.make_worktree(t)
        t = self.t.load(t['id'])
        wt = Path(t['worktree'])
        self.assertTrue((wt / '.git').is_dir(), 'agy 持久对话工作区是 clone')
        (wt / '_tmp').mkdir(exist_ok=True)
        (wt / '_tmp' / 'draft.md').write_text('keep-hand-over\n', encoding='utf-8')
        real_git, host_on_wt = self.t.git, []
        def spy_git(repo, *a):
            if os.path.realpath(str(repo)) == os.path.realpath(str(wt)): host_on_wt.append((str(repo), a))
            return real_git(repo, *a)
        real_clone, clone_calls = self.t.clone_git, []
        def spy_clone(task, *a, **kw):
            clone_calls.append((task, a))
            return real_clone(task, *a, **kw)
        with mock.patch.object(self.t, 'git', spy_git), mock.patch.object(self.t, 'clone_git', spy_clone):
            prompt = self.t.hand_over(t['id'], '模型请求超了', '', '', ask=False)
        t2 = self.t.load(t['id'])
        self.assertTrue(prompt)
        self.assertEqual(host_on_wt, [], 'clone 上绝不在宿主机跑 tk.git')
        self.assertTrue(any('log' in a for _, a in clone_calls), clone_calls)
        self.assertTrue(any('diff' in a for _, a in clone_calls), clone_calls)
        self.assertTrue(all(task.get('_git_probe_sandbox') for task, _ in clone_calls), '回退摘要走 persistent_clone_box_task 探针沙箱')
        self.assertEqual(t2['worktree'], t['worktree'], '共享工作区路径不变')
        self.assertFalse(Path(str(wt) + '.claude').exists(), '不挪到 .claude')
        self.assertTrue((wt / '.git').is_dir(), '工作区仍是 clone')
        self.assertEqual((wt / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-hand-over\n', '_tmp 草稿保留')
        self.assertTrue(t2.get('clone'), '持久 clone 的 clone 标记保持 True')

        # 持久对话非 clone（claude）脏工作区：锁内真跑 archive_wip 不死锁，存档后切 boxed 智能体为 clone 且 _tmp 草稿完好
        def new_claude(member):
            self.add(member, line='写稿')
            x = self._chat_task(member, '写稿', agent='claude', model='sonnet', effort='high', status='approved')
            self.assertTrue(self.t.is_persistent_chat_worktree(x))
            self.t.update(x['id'], session_started=True)
            self.t.make_worktree(self.t.load(x['id']))
            return self.t.load(x['id'])

        c = new_claude('Cleo')
        wtc = Path(c['worktree'])
        self.assertFalse((wtc / '.git').is_dir(), '默认范围 Claude 初始是非 clone')
        (wtc / '_tmp').mkdir(exist_ok=True)
        (wtc / '_tmp' / 'draft.md').write_text('keep-handover-tmp\n', encoding='utf-8')
        (wtc / 'outside.txt').write_text('dirty-outside\n', encoding='utf-8')
        prompt2 = self.t.hand_over(c['id'], '模型请求超了', '', '', ask=False)
        c2 = self.t.load(c['id'])
        self.assertTrue(prompt2)
        self.assertTrue(self.t.agent_of(c2).boxed, '切到沙箱里的 boxed 智能体')
        self.assertEqual(c2['worktree'], c['worktree'], '共享工作区路径不变')
        arch, wip = c2.get('archive_branch') or '', c2.get('handover_wip') or ''
        self.assertTrue(arch.startswith('bot/'), c2)
        self.assertEqual(c2.get('branch'), arch, 'branch 写回真实存档分支')
        self.assertRegex(wip, r'^[0-9a-f]{7,}$')
        self.assertEqual(self._git(self.repo, 'show', f'{arch}:outside.txt'), 'dirty-outside', '主仓存档分支含脏文件')
        self.assertTrue(self._git(self.repo, 'rev-parse', f'{arch}^{{commit}}').startswith(wip))
        takeover2 = c2.get('takeover') or ''
        self.assertIn(arch, takeover2)
        self.assertIn(wip, takeover2)
        self.t.make_worktree(c2)
        c3 = self.t.load(c['id'])
        self.assertEqual(c3['worktree'], c['worktree'], '共享工作区路径保留')
        self.assertTrue((wtc / '.git').is_dir(), 'make_worktree 安全转为 clone')
        self.assertTrue(c3.get('clone'))
        self.assertEqual((wtc / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-handover-tmp\n', '转 clone 后 _tmp 草稿完好')

        # archive_wip 返回错误：hand_over 抛 RuntimeError 且不改任务 agent
        d = new_claude('Fay')
        wtd = Path(d['worktree'])
        self.assertFalse((wtd / '.git').is_dir(), '默认范围 Claude 初始是非 clone')
        (wtd / 'dirty.txt').write_text('keep-dirty\n', encoding='utf-8')
        before = self.t.load(d['id'])
        with mock.patch.object(self.t, 'archive_wip', return_value=('', '存档失败啦')):
            with self.assertRaises(RuntimeError) as cm:
                self.t.hand_over(d['id'], '模型请求超了', '', '', ask=False)
        self.assertIn('存档失败啦', str(cm.exception))
        after = self.t.load(d['id'])
        self.assertEqual(after.get('agent'), before.get('agent'), '存档失败不改任务 agent')
        self.assertEqual(after.get('branch'), before.get('branch'))
        self.assertEqual((wtd / 'dirty.txt').read_text(encoding='utf-8'), 'keep-dirty\n')

    def test_to_agent_persistent_chat_preserves_tmp_and_archives_dirty_before_clone_switch(self):
        """持久对话工作区 to_agent：脏改动先存档并记 arch_b/短哈希、不 move 工作树；仅 _tmp 不存档；clone 摘要走沙箱；存档失败拒绝且不改任务。"""
        self.t.T['agents']['zcode'] = {'cmd': ['/bin/true'], 'repos': [str(self.e.repo)], 'model': 'GLM-5.4'}
        old_ready = self.t.agents.ZCode.ready
        self.t.agents.ZCode.ready = lambda s: True
        self.addCleanup(setattr, self.t.agents.ZCode, 'ready', old_ready)

        def new_claude(member):
            self.add(member, line='写稿')
            x = self._chat_task(member, '写稿', agent='claude', model='sonnet', effort='high', status='approved')
            self.assertTrue(self.t.is_persistent_chat_worktree(x))
            self.t.update(x['id'], session_started=True)
            self.t.make_worktree(self.t.load(x['id']))
            return self.t.load(x['id'])

        # 1) 非 clone 脏工作区：_tmp 外改动先归档到主仓 arch_b，takeover/handover_wip 准确，再转 clone 保留 _tmp
        t = new_claude('Ann')
        wt = Path(t['worktree'])
        self.assertFalse((wt / '.git').is_dir(), '默认范围 Claude 初始是非 clone')
        (wt / '_tmp').mkdir(exist_ok=True)
        (wt / '_tmp' / 'draft.md').write_text('keep-tmp\n', encoding='utf-8')
        (wt / 'outside.txt').write_text('dirty-outside\n', encoding='utf-8')
        res = self.t.to_agent(t['id'], 'zcode')
        self.assertEqual(res, '', res)
        t2 = self.t.load(t['id'])
        self.assertEqual(t2['worktree'], t['worktree'], '共享工作区路径保留')
        self.assertFalse(Path(str(wt) + '.claude').exists(), '不调用 worktree move')
        self.assertEqual((wt / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-tmp\n', '_tmp 草稿保留')
        arch, wip = t2.get('archive_branch') or '', t2.get('handover_wip') or ''
        self.assertTrue(arch.startswith('bot/'), t2)
        self.assertEqual(t2.get('branch'), arch, 'branch 写回真实存档分支')
        self.assertRegex(wip, r'^[0-9a-f]{7,}$')
        self.assertEqual(self._git(self.repo, 'show', f'{arch}:outside.txt'), 'dirty-outside', '改动已拉到主仓存档分支')
        self.assertTrue(self._git(self.repo, 'rev-parse', f'{arch}^{{commit}}').startswith(wip))
        takeover = t2.get('takeover') or ''
        self.assertIn(arch, takeover)
        self.assertIn(wip, takeover)
        self.t.make_worktree(self.t.load(t['id']))
        t3 = self.t.load(t['id'])
        self.assertEqual(t3['worktree'], t['worktree'])
        self.assertTrue((wt / '.git').is_dir(), 'make_worktree 安全转为 clone')
        self.assertTrue(t3.get('clone'))
        self.assertEqual((wt / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-tmp\n', '转 clone 后 _tmp 完好')

        # 2) 仅 _tmp：不产生多余存档分支，草稿完好，随后也能安全转 clone
        b = new_claude('Ben')
        wtb = Path(b['worktree'])
        (wtb / '_tmp').mkdir(exist_ok=True)
        (wtb / '_tmp' / 'draft.md').write_text('tmp-only\n', encoding='utf-8')
        branches0 = set(self._git(self.repo, 'for-each-ref', '--format=%(refname:short)', 'refs/heads/').splitlines())
        resb = self.t.to_agent(b['id'], 'zcode')
        self.assertEqual(resb, '', resb)
        b2 = self.t.load(b['id'])
        self.assertFalse(b2.get('archive_branch'), '仅有 _tmp 不建存档')
        self.assertEqual(b2.get('handover_wip') or '', '')
        self.assertEqual(b2.get('branch'), b['branch'])
        branches1 = set(self._git(self.repo, 'for-each-ref', '--format=%(refname:short)', 'refs/heads/').splitlines())
        self.assertEqual(branches1 - branches0, set(), '没有多余存档分支')
        self.assertEqual((wtb / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'tmp-only\n')
        self.t.make_worktree(self.t.load(b['id']))
        self.assertTrue((wtb / '.git').is_dir(), '仅 _tmp 也能安全转 clone')
        self.assertEqual((wtb / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'tmp-only\n')

        # 3) 持久 clone：读摘要走沙箱 clone_git，不在宿主机 wt 上跑 tk.git，clone 保持 True
        self.add('Cid', line='写稿')
        seed = self._chat_task('Cid', '写稿', agent='agy', model='gemini-4-neon-medium', status='done')
        self.t.make_worktree(seed)
        seed = self.t.load(seed['id'])
        wtc = Path(seed['worktree'])
        self.assertTrue((wtc / '.git').is_dir(), '先由 agy 建好持久 clone')
        c = self._chat_task('Cid', '写稿', agent='claude', model='sonnet', effort='high', status='approved', session_started=True)
        self.assertEqual(c['worktree'], seed['worktree'], '同桶共享持久 clone 工作区')
        (wtc / '_tmp').mkdir(exist_ok=True)
        (wtc / '_tmp' / 'draft.md').write_text('clone-tmp\n', encoding='utf-8')
        real_git, host_on_wt = self.t.git, []
        def spy_git(repo, *a):
            if os.path.realpath(str(repo)) == os.path.realpath(str(wtc)): host_on_wt.append((str(repo), a))
            return real_git(repo, *a)
        real_clone, clone_calls = self.t.clone_git, []
        def spy_clone(task, *a, **kw):
            clone_calls.append((task, a))
            return real_clone(task, *a, **kw)
        with mock.patch.object(self.t, 'git', spy_git), mock.patch.object(self.t, 'clone_git', spy_clone):
            resc = self.t.to_agent(c['id'], 'zcode')
        c2 = self.t.load(c['id'])
        self.assertEqual(resc, '', resc)
        self.assertEqual(host_on_wt, [], 'clone 上绝不跑宿主机 tk.git')
        self.assertTrue(any('log' in a for _, a in clone_calls), clone_calls)
        self.assertTrue(any('diff' in a for _, a in clone_calls), clone_calls)
        self.assertTrue(all(task.get('_git_probe_sandbox') for task, _ in clone_calls), '摘要走探针沙箱副本')
        self.assertTrue(c2.get('clone'), 'clone 保持 True')
        self.assertTrue((wtc / '.git').is_dir())
        self.assertEqual((wtc / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'clone-tmp\n')

        # 4) archive_wip 失败：失败关闭拒绝切换，任务状态与工作区都不改
        d = new_claude('Dee')
        wtd = Path(d['worktree'])
        (wtd / '_tmp').mkdir(exist_ok=True)
        (wtd / '_tmp' / 'draft.md').write_text('keep-tmp\n', encoding='utf-8')
        (wtd / 'dirty.txt').write_text('keep-dirty\n', encoding='utf-8')
        before = self.t.load(d['id'])
        with mock.patch.object(self.t, 'archive_wip', return_value=('', '存档失败啦')):
            resd = self.t.to_agent(d['id'], 'zcode')
        self.assertTrue(resd.startswith('没提交的改动存不下来：'), resd)
        self.assertIn('存档失败啦', resd)
        after = self.t.load(d['id'])
        for k in ('agent', 'status', 'branch', 'worktree'):
            self.assertEqual(after.get(k), before.get(k), k)
        self.assertEqual(after.get('handover_wip'), before.get('handover_wip'))
        self.assertFalse(after.get('archive_branch'))
        self.assertEqual((wtd / '_tmp' / 'draft.md').read_text(encoding='utf-8'), 'keep-tmp\n')
        self.assertEqual((wtd / 'dirty.txt').read_text(encoding='utf-8'), 'keep-dirty\n')
