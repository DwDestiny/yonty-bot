"""直达通道（5.0）：主人的话原样交给成员，成员的话原样回到主人，主控只收抄送。

Input:  test_ops_cmds.Harness 生成的临时实例（scaffold 生成；Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import subprocess
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC  # noqa: E402


class DirectBase(OC.Harness):
    def setUp(self):
        super().setUp()
        orig, self.n_lark = self.b.lark, 0
        def lark(args, stdin=None, timeout=60):
            r = orig(args, stdin, timeout)
            if '+messages-send' not in args: return r
            self.n_lark += 1   # 假 lark-cli 给发出去的消息一个 ID，引用回复靠它认
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': f'om_dm{self.n_lark}'}}), stderr='')
        self.b.lark = lark
        self.M, self.me = self.t.members, self.t._me()
        self.repo = str(self.e.repo)
        self.seed = self.e.task(status='done'); self.t.update(self.seed['id'], posted=99)   # 有 proj 这个项目
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        self.lead = self.member('Max', title='宣发经理')
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'member': 'Max'}, self.ctx)
        self.assertTrue(ok, msg)

    def member(self, name, **kw):
        kw.setdefault('intro', '测试成员'); kw.setdefault('objective', '把活做好')
        ok, msg = self.M.command(self.me, 'member', dict(kw, do='add', name=name, repo=self.repo), self.ctx)
        self.assertTrue(ok, msg)
        return self.M.get(self.me, name)

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        return ev

    def mine(self, name='Max'):
        return [t for t in self.t.all_tasks() if t.get('member') == name and t['id'] != self.seed['id']]

    def said(self): return '\n'.join(c for a, _, c in self.e.sent if a == 'reply')

    def dms(self):
        """发给主人私聊的话（服务直接发的，不是回复某条消息）。"""
        return [c for a, args, c in self.e.sent if a == 'lark' and 'messages-send' in args and '--user-id' in args]


class RouteTest(DirectBase):
    def test_prefix_routes_to_member_without_main_control(self):
        """“成员名：”开头：服务直接送到成员，回一行已送到，不进主控队列；原话去掉前缀其余一字不动，带主人身份。"""
        n = len(self.e.streams)
        self.say('Max：把首页改版\n第二行  两个空格')
        self.assertEqual(self.e.streams[n:], [])
        self.assertIn('已送到 Max', self.said())
        t = self.mine()[0]
        self.assertTrue(t['chat']); self.assertTrue(t['requester']['owner'])
        ins = [x for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual(ins[0]['text'], '把首页改版\n第二行  两个空格')
        self.assertTrue(self.t.personal(ins[0])); self.assertEqual(ins[0]['who'], self.b.OWNER_NAME)
        self.assertTrue(any(d['kind'] == '直达去前缀' for d in self.e.decisions()))

    def test_at_prefix_and_unknown_name(self):
        self.say('@Max 看一下 http://a.b/c')
        self.assertEqual([x['text'] for x in self.t.inbox_items(self.mine()[0]['id'])][0], '看一下 http://a.b/c')
        n = len(self.mine())
        self.say('没有这个人：随便说')
        self.assertEqual(len(self.mine()), n)   # 不是成员名：不当路由前缀，给主控

    def test_talking_state_expires_and_back(self):
        key = 'p2p:oc_p'
        self.assertEqual(self.b.talk_set(key, 'Max'), '')
        self.assertEqual(self.b.talk_get(key), 'Max')
        self.say('接着说，不用前缀')
        self.assertEqual(self.t.inbox_items(self.mine()[0]['id'])[0]['text'], '接着说，不用前缀')
        d = self.b.talk_load(); d[key]['ts'] -= 31 * 60; self.b.save(self.b.TALK_FILE, d)
        self.assertIsNone(self.b.talk_get(key))
        self.b.talk_set(key, 'Max'); self.b.talk_clear(key)
        self.assertIsNone(self.b.talk_get(key))
        self.b.talk_set(key, 'Max'); self.say('主控：回主控吧')
        self.assertIsNone(self.b.talk_get(key))

    def test_talking_only_for_owner_private_and_active_member(self):
        self.member('Bob', parent='Max')
        self.b.talk_set('p2p:oc_p', 'Bob'); self.b.talk_set('grp:oc_g', 'Bob')
        self.assertIsNone(self.b.route(self.e.ev('随便说', chat='oc_g', chat_type='group')), '群里不开对话中')
        self.assertIsNone(self.b.route(self.e.ev('随便说', sender='ou_mate')), '同事私聊不走主人的对话中')
        ok, msg = self.M.command(self.me, 'member', {'do': 'retire', 'name': 'Bob', 'why': 'x'}, self.ctx); self.assertTrue(ok, msg)
        self.assertIsNone(self.b.talk_get('p2p:oc_p'), '成员退场，对话中作废')


class TalkCommandTest(DirectBase):
    """/talk 成员名、/back：进出“对话中”（规格 12.1）。从 b.dispatch 进，不起主控的模型。"""

    def test_talk_sets_and_back_clears(self):
        self.say('/talk Max')
        self.assertEqual(self.b.talk_get('p2p:oc_p'), 'Max')
        self.assertIn('Max', self.said()); self.assertEqual(self.e.streams, [], '斜杠命令不起主控的模型')
        self.say('接着说，不加前缀')
        t = self.mine()[0]
        self.assertEqual(self.t.inbox_items(t['id'])[0]['text'], '接着说，不加前缀', '对话中的话原样直达，主控没经手')
        self.assertEqual(self.e.streams, [])
        self.e.sent.clear(); self.say('/back')
        self.assertIsNone(self.b.talk_get('p2p:oc_p'))
        self.assertIn('回到主控', self.said()); self.assertEqual(self.e.streams, [])
        self.assertIsNone(self.b.route(self.e.ev('现在这句给主控')), '/back 之后不再直达')

    def test_back_without_talking_and_status(self):
        self.say('/back'); self.assertIn('本来就没', self.said())
        self.e.sent.clear(); self.say('/talk'); self.assertIn('没有在跟成员对话', self.said())
        self.e.sent.clear(); self.say('/talk Max'); self.e.sent.clear(); self.say('/talk')
        self.assertIn('正在跟 Max 对话', self.said()); self.assertEqual(self.e.streams, [])

    def test_talk_unknown_member_or_no_lead_is_refused(self):
        self.say('/talk 没这个人')
        self.assertIsNone(self.b.talk_get('p2p:oc_p')); self.assertIn('没设成', self.said()); self.assertEqual(self.e.streams, [])

    def test_talk_only_for_owner_in_private(self):
        self.say('/talk Max', chat='oc_g', chat_type='group')
        self.assertIsNone(self.b.talk_get('grp:oc_g')); self.assertIn('群里不开', self.said())
        self.e.sent.clear(); self.say('/talk Max', sender='ou_mate')
        self.assertIsNone(self.b.talk_get('p2p:ou_mate')); self.assertIn('只有', self.said())
        self.assertEqual(self.e.streams, [])

    def test_help_lists_talk_and_back(self):
        h = self.b.help_text(self.e.ev('/help'), True)
        self.assertIn('/talk 成员名', h); self.assertIn('/back', h)
        self.assertTrue(all(len(l) <= 48 for l in h.split('\n')), '/help 每行不超过 48 个字符')


class ChatTurnNoShipTest(DirectBase):
    """对话的一轮（chat 任务）不能推分支、不能建合并请求：服务端硬拦（规格 12.5），不只写在提示词里。"""

    def chat_task(self):
        self.say('Max：现在几点了')
        t = self.mine()[0]; self.assertTrue(t['chat'])
        return self.t.load(t['id'])

    def test_hook_blocks_push_and_mr_in_chat_turn_even_for_owner(self):
        env = dict(FCB_CHAT='1', FCB_OWNER='1')
        for c in ('git push origin bot/x', 'git -C /tmp/w push -u origin bot/x:bot/x', 'gh pr create --draft --title x', 'python3 tasks.py mr --title x',
                  'env -u FCB_CHAT git push origin bot/x', 'cd w && git commit -m x && git push'):
            r = self.e.bash('git_guard.py', c, **env)
            self.assertEqual(r.returncode, 2, c); self.assertIn('对话', r.stderr, c)
        self.assertEqual(self.e.bash('git_guard.py', 'git status', **env).returncode, 0, '查看照常')
        self.assertEqual(self.e.bash('git_guard.py', 'git push origin bot/x', FCB_OWNER='1').returncode, 0, '不是对话的一轮：主人推 bot/ 分支照旧')

    def test_run_env_marks_chat_task_only(self):
        t = self.chat_task()
        self.assertEqual(self.t.run_env(t).get('FCB_CHAT'), '1')
        self.assertIsNone(self.t.run_env(dict(t, chat=False)).get('FCB_CHAT'))

    def test_git_pre_push_hook_refuses_in_chat_turn(self):
        hook = self.e.inst / 'hooks' / 'git' / 'pre-push'
        self.assertTrue(hook.exists())
        line = 'refs/heads/bot/x ' + '1' * 40 + ' refs/heads/bot/x ' + '0' * 40 + '\n'
        r = subprocess.run([sys.executable, str(hook)], input=line, capture_output=True, text=True, cwd=self.repo, env=self.e.clean_env(FCB_CHAT='1', FCB_OWNER='1'))
        self.assertEqual(r.returncode, 1); self.assertIn('对话', r.stderr)

    def test_service_publish_skips_chat_task(self):
        t = self.chat_task()
        self.git('branch', t['branch'])   # 工作树分支就位
        self.assertEqual(self.t.agent_publish(t, '答复'), '')
        self.assertEqual(self.git('ls-remote', '--heads', 'origin', t['branch']), '', '远端不该有对话那一轮的分支')
        self.assertIn('推', self.t.agent_publish(dict(t, chat=False), '答复'), '对照：不是对话的任务服务照旧推')
        self.assertNotEqual(self.git('ls-remote', '--heads', 'origin', t['branch']), '')

    def test_mr_command_refuses_chat_branch(self):
        t = self.chat_task()
        self.git('branch', t['branch'])
        self.git('push', '-q', 'origin', t['branch'])   # 就算分支已经在远端
        r = self.e.cli('mr', '--title', 'x', '--repo', self.repo, '--branch', t['branch'])
        self.assertNotEqual(r.returncode, 0); self.assertIn('对话的一轮', r.stderr + r.stdout)

    def test_prompt_tells_chat_turn_not_to_ship(self):
        t = self.chat_task()
        self.assertIn('不推送', self.t.mr_note(t, 'origin/main')); self.assertIn('不建合并请求', self.t.mr_note(t, 'origin/main'))

    def git(self, *a):
        return subprocess.run(['git', '-C', self.repo, *a], capture_output=True, text=True).stdout.strip()


class MainLineTest(DirectBase):
    def test_main_line_owner_words_verbatim_reply_verbatim_quote_back(self):
        """主人私聊一句话 → 主控 handoff → 成员收到的指令与原话逐字相等且带主人身份 → 成员回话原样到主人、主控模型没被起 → 引用回复送回同一成员。"""
        words = '把首页的价格表重写一遍，\n  要有三档。别动登录页。'
        self.turns([('已经交给 Max。', [(['handoff', '--to', 'Max'], '主人上周说过要对齐定价页')])])
        self.say(words)
        t = self.mine()[0]
        ins = self.t.inbox_items(t['id'])
        own = [x for x in ins if x['kind'] == '指令']
        self.assertEqual(len(own), 1); self.assertEqual(own[0]['text'], words)
        self.assertTrue(self.t.personal(own[0]))
        memo = [x for x in ins if x['kind'] == '留言']
        self.assertEqual([x['text'] for x in memo], ['主人上周说过要对齐定价页']); self.assertFalse(memo[0]['owner']); self.assertEqual(memo[0]['who'], '主控')
        ctrl0 = len(self.e.streams)
        self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
        self.t.event(t['id'], 'done', '价格表改好了 [收到 i1]\n分支 x', body='价格表改好了 [收到 i1]\n分支 x', note='验证过了')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        dm = self.dms()
        self.assertEqual(len(dm), 1, (self.e.out()[-600:], [r['status'] for r in self.t.dl.load(self.me)]))
        self.assertTrue(dm[0].startswith('【Max · 宣发经理】\n价格表改好了'), dm[0])
        self.assertNotIn('[收到', dm[0]); self.assertIn('服务注：验证过了', dm[0])
        self.assertEqual(len(self.e.streams), ctrl0, '主控模型没被起')
        self.assertEqual(self.t.load(t['id'])['posted'], 1)
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct')][0]
        self.assertEqual(rec['from']['type'], 'member'); self.assertNotIn('task', rec['from'])
        self.assertIn('Max', self.b.cc_text()); self.assertIn('→主人', self.b.cc_text())
        mid = [k for k, v in self.b.posted.items() if v == rec['id']][0]
        n0 = len(self.e.streams)
        ev = dict(self.e.ev('可以，三档里中间那档推荐'), parent_id=mid); self.b.dispatch(ev); self.e.drain()
        self.assertEqual(len(self.e.streams), n0, '引用回复不进主控')
        t2 = self.t.load(t['id'])
        back = [x for x in self.t.inbox_items(t['id']) if x['text'] == '可以，三档里中间那档推荐']
        self.assertEqual(len(back), 1); self.assertTrue(self.t.personal(back[0]))
        self.assertEqual(t2['status'], 'approved'); self.assertIn('已送到 Max', self.said())

    def test_main_control_words_never_carry_owner_identity(self):
        """主控写的话（协调留言）署名主控、不带主人身份；超过 300 字被拒收。"""
        self.turns([('好', [(['handoff', '--to', 'Max'], '说' * 301)])])
        self.say('随便一句')
        self.assertFalse(self.receipts()[-1]['ok']); self.assertIn('300', self.receipts()[-1]['error'])
        self.assertEqual(self.mine(), [])
        self.turns([('好', [(['handoff', '--to', 'Max'], '背景')])])
        self.say('再说一句')
        t = self.mine()[0]
        for x in self.t.inbox_items(t['id']):
            if x['kind'] == '留言': self.assertFalse(self.t.personal(x))

    def test_non_owner_group_message_goes_to_lead_without_owner_identity(self):
        self.b.bindings['oc_g'] = 'proj'
        self.say('这个页面有个错字', sender='ou_mate', chat='oc_g', chat_type='group')
        t = self.mine()[0]
        x = self.t.inbox_items(t['id'])[0]
        self.assertFalse(x['owner']); self.assertFalse(self.t.personal(x))
        self.assertEqual(t['origin']['chat_id'], 'oc_g')


if __name__ == '__main__':
    unittest.main()
