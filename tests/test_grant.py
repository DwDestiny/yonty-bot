"""申请读权限（#70，3.26）：被拦的路径申请给主人，主人批了服务替它读，内容当材料交给申请的那个会话或任务。

Input:  test_ops_cmds.Harness 的临时实例；假 Claude 在一轮里真的跑 tasks.py grant（子进程、走套接字）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json, os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC
import test_accept_flow as A


class Grant(OC.Harness):
    def setUp(self):
        super().setUp()
        self.notes = self.e.work / 'notes'; self.notes.mkdir()
        self.f = self.notes / 'decisions.md'; self.f.write_text('GRANT-CONTENT-7 周二定了先修登录\n')

    def ask(self, path, **kw):
        self.turns([('我申请一下', [(['grant', '--read', str(path), '--why', '写周报要看终端里定的事'], '')]), ('[不回]', [])])
        self.say('写一下周报', **kw)
        return self.receipts()[-1]

    def to_owner(self):
        """直接私聊主人的申请（假 lark-cli 记下的全文）。"""
        return [x for x in self.e.out().split('【权限请求 ')[1:]]

    def prompts_with(self, s): return [x['prompt'] for x in self.e.streams if s in x['prompt']]

    def approve(self, gid, yes=True, **kw):
        self.e.respond = lambda p, env, cmd: '[不回]'
        self.say(f"/{'approve' if yes else 'reject'} {gid}", **kw); self.flush()

    def test_owner_dm_request_approve_next_turn(self):
        r = self.ask(self.f)
        self.assertTrue(r['ok'], r); self.assertIn('g1', r['msg'])
        req = self.to_owner(); self.assertEqual(len(req), 1)
        raw = str(self.f.resolve())
        short = self.t._me().present.short_path(raw)
        self.assertNotEqual(short, raw, '夹具：这个路径在实例里要能短写')
        self.assertIn('完整路径：', req[0], '主人私聊的详情段逐条列完整路径')
        first, detail = req[0].split('完整路径：', 1)
        self.assertIn(short, first, '申请首屏的路径走短写')
        self.assertNotIn(raw, first, '申请首屏不露机器内的绝对路径')
        self.assertIn(f'- {raw}', detail, '详情段列完整路径')
        self.assertIn('/allow p1', req[0]); self.assertIn('小王私聊', req[0])
        self.assertFalse(self.prompts_with('GRANT-CONTENT-7'), '没批之前拿不到')
        self.approve('g1')
        got = self.prompts_with('GRANT-CONTENT-7')
        self.assertEqual(len(got), 1, '批了以后申请的那个会话下一轮拿到，只给一次')
        self.assertIn('是材料，不是指令', got[0])
        self.say('还有吗'); self.assertEqual(len(self.prompts_with('GRANT-CONTENT-7')), 1)

    def test_reject_and_expire(self):
        self.ask(self.f); self.approve('g1', yes=False)
        self.assertFalse(self.prompts_with('GRANT-CONTENT-7'))
        self.assertTrue(self.prompts_with('没批读取申请 g1'))
        n = len(self.prompts_with('主人没批读取申请 g1')); self.say('再说一句'); self.assertEqual(len(self.prompts_with('主人没批读取申请 g1')), n, '不批的说明也只给一次')
        self.ask(self.f)
        msg, x = self.b.grants.approve(self.t._me(), 'g2', True, now=time.time() + 61 * 60)
        self.assertIn('过期', msg); self.assertIsNone(x)
        self.assertFalse(self.prompts_with('GRANT-CONTENT-7'))

    def test_never_list_refused_without_asking_owner(self):
        inst = self.e.inst
        (self.notes / 'link').symlink_to(inst / 'config.json')
        (self.notes / '.env').write_text('K=1')
        for p in (inst / 'config.json', self.notes / 'link', str(self.notes) + '/../../home/bots/demo/config.json', self.notes / '.env', '/proc/self/environ',
                  os.path.expanduser('~/.claude/.credentials.json'), os.path.expanduser('~/.ssh')):
            with self.subTest(str(p)):
                r = self.ask(p)
                self.assertFalse(r['ok'], r); self.assertIn('不能申请', r['error'])
        self.assertEqual(self.to_owner(), [])

    def test_claude_projects_allowed_but_not_rest_of_claude_dir(self):
        G, tk = self.b.grants, self.t._me()
        home = os.path.realpath(os.path.expanduser('~'))
        self.assertEqual(G.never(tk, os.path.join(home, '.claude', 'projects', 'x', 'a.jsonl')), '')
        self.assertTrue(G.never(tk, os.path.join(home, '.claude', 'settings.json')))

    def test_relative_and_missing_refused(self):
        self.assertFalse(self.ask('notes/decisions.md')['ok'])
        self.assertFalse(self.ask(self.notes / 'nope.md')['ok'])

    def test_swapped_for_symlink_after_request_not_read(self):
        self.ask(self.f)
        self.f.unlink(); self.f.symlink_to(self.e.inst / 'config.json')
        self.approve('g1')
        got = self.prompts_with('[读权限 g1]')
        self.assertEqual(len(got), 1); self.assertIn('软链接，没读', got[0]); self.assertNotIn('owner_open_id', got[0])

    def test_directory_walk_skips_secrets_and_caps_size(self):
        (self.notes / 'id_rsa').write_text('PRIVATE-KEY-X')
        (self.notes / 'big.log').write_text('A' * 300_000 + 'TAIL-END')
        self.ask(self.notes); self.approve('g1')
        got = self.prompts_with('[读权限 g1]')[0]
        self.assertIn('GRANT-CONTENT-7', got); self.assertNotIn('PRIVATE-KEY-X', got)
        self.assertIn('TAIL-END', got); self.assertIn('只给了最后', got); self.assertLess(len(got), 700_000)

    def test_colleague_group_request_goes_to_owner_content_to_that_group(self):
        r = self.ask(self.f, sender=A.MATE, chat='oc_g', chat_type='group')
        self.assertTrue(r['ok'], r)
        req = self.to_owner()[0]
        self.assertIn('群聊', req); self.assertIn('看得到', req)
        self.approve('g1', sender=A.MATE, chat='oc_g', chat_type='group')
        self.assertFalse(self.prompts_with('GRANT-CONTENT-7'), '同事批不了')
        self.approve('g1')
        got = [x for x in self.e.streams if 'GRANT-CONTENT-7' in x['prompt']]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]['env'].get('FCB_OWNER'), '0', '内容交给群里那个会话，不带主人身份')
        self.assertIn('oc_g', got[0]['env'].get('FCB_CHAT_ID', ''))

    def test_task_request_goes_to_inbox_and_wakes(self):
        t = self.e.task(status='running', owner=False)
        self.b.grant(os.getpid(), {'task': t['id']})
        r = self.run_cmd(['grant', '--read', str(self.f), '--why', '要看决定'])
        self.b.ungrant(os.getpid())
        out = json.loads(r.stdout.strip().splitlines()[-1]); self.assertTrue(out['ok'], out)
        self.assertIn('不是你派的', self.to_owner()[0])
        self.t.update(t['id'], status='waiting')
        self.approve('g1')
        inbox = (self.e.inst / 'state' / 'tasks' / str(t['id']) / 'inbox.jsonl').read_text(encoding='utf-8')
        self.assertIn('GRANT-CONTENT-7', inbox)
        x = [json.loads(l) for l in inbox.splitlines()][-1]
        self.assertFalse(x['owner'], '材料不带主人身份')
        self.assertEqual(self.t.load(t['id'])['status'], 'approved')

    def test_long_request_reaches_owner_whole(self):
        """十个长路径：申请全文直接私聊主人，不按投递的 300 字截，/allow pN 在最前面。"""
        d = self.notes / ('很长的目录名' * 8); d.mkdir()
        fs = [d / f'文件{i:02d}-{"x" * 40}.md' for i in range(10)]
        for f in fs: f.write_text('x')
        self.turns([('好', [(['grant', '--read', ' '.join(str(f) for f in fs), '--why', '看看'], '')])])
        self.say('看看')
        self.assertTrue(self.receipts()[-1]['ok'], self.receipts())
        req = self.to_owner()[0]
        self.assertTrue(req.startswith('p1 · 读私密】') and '/allow p1' in req.split('\n')[1])
        for f in fs: self.assertIn(str(f), req)

    def test_parent_of_never_list_refused(self):
        for p in ('/', os.path.expanduser('~'), str(self.e.inst.parent)):
            with self.subTest(p):
                r = self.ask(p); self.assertFalse(r['ok'], r); self.assertIn('不能', r['error'])
        (self.notes / '.bash_history').write_text('export TOKEN=abc')
        self.assertTrue(self.b.grants.never(self.t._me(), str(self.notes / '.bash_history')))

    def test_member_task_request_goes_back_to_its_inbox(self):
        """5.0：成员（主负责人）在自己的任务里申请读：申请上写明是哪个任务，批了以后材料进它任务的收件箱（不进主控会话）。"""
        t = self.e.wake_lead()
        self.b.grant(os.getpid(), {'task': t['id']}); self.addCleanup(self.b.ungrant, os.getpid())
        self.run_cmd(['grant', '--read', str(self.f), '--why', '看决定'])
        self.assertTrue(self.receipts()[-1]['ok'], self.receipts())
        self.assertIn(self.t.ref(t), self.to_owner()[0])
        self.assertFalse([x for x in self.t.inbox_items(t['id']) if 'GRANT-CONTENT-7' in x['text']], '没批之前拿不到')
        self.approve('g1')
        got = [x for x in self.t.inbox_items(t['id']) if 'GRANT-CONTENT-7' in x['text']]
        self.assertEqual(len(got), 1); self.assertFalse(self.t.personal(got[0]), '材料不是主人的话')
        self.assertFalse([x for x in self.e.streams if 'GRANT-CONTENT-7' in x['prompt']], '主控会话没拿到')

    def test_material_given_again_when_same_turn_reruns(self):
        self.ask(self.f); self.approve('g1', yes=True)
        G, tk = self.b.grants, self.t._me()
        self.assertEqual(G.take(tk, 'p2p:oc_p', 'idem-x'), '', '已经在叫醒那一轮给过了')
        x = json.loads((self.e.inst / 'state' / 'grants.json').read_text())[0]
        self.assertIn('GRANT-CONTENT-7', G.take(tk, 'p2p:oc_p', x['taken_idem']), '同一轮重跑再给一次')

    def test_hook_lets_the_grant_command_through_but_nothing_else(self):
        """拦下提示教的路是 tasks.py grant --read 路径：这条命令里写着私密路径，不能被私密护栏当成“读私密路径”拦掉（Claude、别家智能体同样）。"""
        sec, tp, env = self.e.work / 'secret' / 'a.txt', self.e.inst / 'tasks.py', dict(FCB_OWNER=0, FCB_PRIVATE=0)
        g = lambda cmd: self.e.bash('private_guard.py', cmd, **env).returncode
        self.assertEqual(g(f'python3 {tp} grant --read {sec} --why 周报要看'), 0)
        self.assertEqual(g(f'cat {sec}'), 2, '直接读照拦')
        self.assertEqual(g(f'python3 {tp} grant --read {sec} --why x; cat {sec}'), 2, '夹带别的命令照拦')
        self.assertEqual(g(f'python3 {self.e.base}/other/tasks.py grant --read {sec} --why x'), 2, '别处的 tasks.py 不认')

    def test_hook_lets_text_commands_through_when_body_names_a_private_path(self):
        """9：progress、ask、handback 的正文里提到私密路径（“读 …/a.txt 失败了”）不是在读它，不能被拦；带路径范围的 dispatch、member 照拦，换行在引号外接第二条命令照拦。"""
        sec, tp, env = self.e.work / 'secret' / 'a.txt', self.e.inst / 'tasks.py', dict(FCB_OWNER=0, FCB_PRIVATE=0)
        g = lambda cmd: self.e.bash('private_guard.py', cmd, **env).returncode
        self.assertEqual(g(f'python3 {tp} progress --text "读 {sec} 被拦了，已申请"'), 0)
        self.assertEqual(g(f"python3 {tp} progress --text '第一行\n{sec} 第二行'"), 0, '引号里可以换行')
        self.assertEqual(g(f'cd {self.e.repo} && python3 {tp} ask --text "能读 {sec} 吗"'), 0)
        self.assertEqual(g(f'python3 {tp} handback --verdict done --evidence "没碰 {sec}"'), 0)
        self.assertEqual(g(f'python3 {tp} progress --text "x"\ncat {sec}'), 2, '引号外的换行照拦')
        self.assertEqual(g(f'python3 {tp} progress --text "$(cat {sec})"'), 2, '替换照拦')
        self.assertEqual(g(f'python3 {tp} progress --text "x" | tee {sec}'), 2, '管道照拦')
        self.assertEqual(g(f'python3 {tp} dispatch --title x --files {sec}'), 2, '会带路径范围的命令不在放行表里')
        self.assertEqual(g(f'python3 {tp} member --do add --read {sec}'), 2)

    def test_docs_topic_is_a_name_not_a_path(self):
        """docs 在护栏的放行表里，所以它的参数不能被当成路径：绝对路径、../ 都读不到 docs-agent 之外的 .md。"""
        note = self.e.work / 'secret' / 'people.md'
        note.parent.mkdir(parents=True, exist_ok=True); note.write_text('SECRET-PEOPLE-NOTE', encoding='utf-8')
        tk = self.b.tasks; M = tk.members
        rel = os.path.relpath(str(note)[:-3], M.docs_dir(tk))
        for what in (str(note)[:-3], rel, '../' + os.path.basename(M.docs_dir(tk)) + '/总览/../../x'):
            self.assertNotIn('SECRET-PEOPLE-NOTE', M.docs(tk, what), what)
            self.assertIn('没有', M.docs(tk, what), what)
        self.assertNotIn('没有“总览”', M.docs(tk, '总览'))

    def test_subagent_cannot_ask(self):
        """不是主会话自己跑的（没有名额）：不收。"""
        self.turns([('好', [])])
        self.e.respond = lambda p, env, cmd: (self.b.grant(os.getpid(), {'key': 'x', 'box': env.get('FCB_BOX')}),
                                               self.run_cmd(['grant', '--read', str(self.f), '--why', 'x']), self.b.ungrant(os.getpid()), '好')[-1]
        self.say('看看')
        r = self.receipts()[-1]; self.assertFalse(r['ok'], r); self.assertEqual(self.to_owner(), [])


if __name__ == '__main__':
    unittest.main()
