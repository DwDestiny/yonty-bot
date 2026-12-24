"""agy 无论 stream-json 还是 ACP，换工作树都不续旧会话（#692）：同一工作树照续，非 agy 的 cont 智能体不受影响。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 IM；夹具装假 agy/devin）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试（回归：stream-json 跨工作树复用旧会话，agy 钩子按 cwd 核对把工具调用全拦）
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_members import Base  # noqa: E402


class AgyWorktreeResumeTest(Base):
    """照样要能用的（防误拦正例）：
    - 同一工作树下 agy（stream-json 与 acp）照旧续接同一会话；
    - 匹配当前工作区 YB_AGY_WORKSPACE 的常规 Read 工具调用正常放行；
    - 非 agy 的 cont 智能体（如 devin）续接策略不受影响。
    """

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
