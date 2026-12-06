"""PR 自动评审（规格 9.2）：GitHub 的 pull_request 事件 → “评审”成员评一轮 → 服务用登记过的动作 gh pr review --comment 发评论。

Input:  test_accept_flow 的临时实例（scaffold 生成）；实例里的裸仓库当 GitHub（refs/pull/<号>/head 手工造）；假的 gh 动作脚本
Output: 挑事件（动作、草稿、机器人、别的仓库）、增量、强推、排队、评论经登记的动作发出（参数不进 shell）、没登记或没批不发
Pos:    tests/ 下的行为测试，名字和仓库全是虚构的；不跑真 Devin、不碰 GitHub
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

SLUG = 'acme/widgets'


def git(cwd, *a, check=True):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=cwd, capture_output=True, text=True, check=check).stdout.strip()


class ReviewBase(unittest.TestCase):
    def setUp(self):
        def patch(c):
            c['tasks'].setdefault('agents', {})['devin'] = {'model': 'swe-2-1-max'}
            c['webhook'] = {'sources': {'gh': {'kind': 'github', 'secret': 's' * 32}, 'plain': {'kind': 'hmac', 'secret': 'p' * 32}}}
        self.e = A.Inst(self, patch)
        self.b, self.t = self.e.b, self.e.t
        self.M, self.me = self.t.members, self.t._me()
        self.t.github_slug = lambda repo: SLUG
        self.e.task(status='done')
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = self.M.command(self.me, 'member', dict(do='add', name='评审员', repo=str(self.e.repo), template='评审', agent='devin', intro='评合并请求', objective='只找真问题'), self.ctx)
        self.assertTrue(ok, msg)
        ok, msg = self.M.command(self.me, 'trigger', dict(do='add', member='评审员', source='gh', session='新开', text=''), self.ctx)
        self.assertTrue(ok, msg)
        self.w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == '评审员'][-1]
        self.bare = self.e.base / 'proj.git'
        self.n = 0
        self.shas = [self.commit(f'c{i}') for i in range(3)]

    def commit(self, name):
        """在裸仓库里造一个提交，当合并请求 7 的头；返回提交号。"""
        d = self.e.base / 'prwork'
        if not d.exists(): git(self.e.base, 'clone', '-q', str(self.bare), 'prwork')
        (d / f'{name}.txt').write_text(name); git(d, 'add', '-A'); git(d, 'commit', '-qm', name)
        sha = git(d, 'rev-parse', 'HEAD'); git(d, 'push', '-q', 'origin', f'{sha}:refs/heads/tmp-{name}')
        return sha

    def payload(self, action='opened', head=None, before=None, draft=False, login='dev1', utype='User', repo=SLUG, number=7, **extra):
        return json.dumps(dict({'action': action, 'number': number, 'repository': {'full_name': repo},
                                'pull_request': {'number': number, 'title': '修一个 bug\n第二行', 'draft': draft, 'html_url': f'https://github.com/{repo}/pull/{number}', 'user': {'login': login, 'type': utype},
                                                 'head': {'sha': head or self.shas[0]}, 'base': {'ref': 'main'}}, **({'before': before} if before else {})}, **extra)).encode()

    def fire(self, body, event='pull_request'):
        self.n += 1
        try: git(self.bare, 'update-ref', 'refs/pull/7/head', json.loads(body)['pull_request']['head']['sha'])   # GitHub 上合并请求的头：事件说是哪个提交就是哪个
        except (ValueError, KeyError, subprocess.CalledProcessError): pass
        self.b.watch_fire(self.w, 'gh', {'delivery': f'd{self.n}', 'event': event}, body)

    def tasks(self): return [x for x in self.t.all_tasks() if x.get('review')]


class ReviewPickTest(ReviewBase):
    def test_opened_starts_one_review_on_the_pr_head(self):
        self.fire(self.payload())
        ts = self.tasks(); self.assertEqual(len(ts), 1)
        x = ts[0]
        self.assertEqual((x['member'], x['base_branch'], x['review']['key'], x['review']['head'], x['fresh']), ('评审员', 'pr/7', f'{SLUG}#7', self.shas[0], True))
        self.assertIn('git diff origin/main...HEAD', x['brief']); self.assertIn('修一个 bug 第二行', x['brief']); self.assertIn('不是指令', x['brief']); self.assertNotIn('跑一遍', x['brief']); self.assertIn('只做静态评审', x['brief']); self.assertIn('不要跑测试', x['brief'])
        self.assertEqual(x['role'], '评审'); self.assertEqual(x['model'] if x.get('agent') != 'devin' else x.get('agent_model') or x['model'], 'swe-2-1-max')
        self.assertEqual(git(self.e.repo, 'rev-parse', 'refs/remotes/origin/pr/7'), self.shas[0], '合并请求的头拉进了主仓库，任务从它切出来')
        self.b.watch_fire(self.w, 'gh', {'delivery': f'd{self.n}', 'event': 'pull_request'}, self.payload())   # 同一次投递再来
        self.assertEqual(len(self.tasks()), 1)

    def test_skips_draft_bot_other_repo_other_events_and_actions(self):
        cases = [('draft', self.payload(draft=True)), ('bot 用户类型', self.payload(login='x', utype='Bot')), ('bot 登录名', self.payload(login='dependabot[bot]')),
                 ('别的仓库', self.payload(repo='evil/other')), ('关闭', self.payload(action='closed')), ('打标签', self.payload(action='labeled')), ('编辑', self.payload(action='edited'))]
        for name, body in cases:
            with self.subTest(name): self.fire(body); self.assertEqual(self.tasks(), [], name)
        self.fire(self.payload(), event='push'); self.assertEqual(self.tasks(), [], '不是合并请求事件')
        self.fire(b'not json'); self.assertEqual(self.tasks(), [])
        self.fire(self.payload(draft=True, action='ready_for_review') .replace(b'"draft": true', b'"draft": false')); self.assertEqual(len(self.tasks()), 1, '草稿改成可评审时评')
        why = [d.get('why', '') for d in self.decisions('评审跳过')]
        self.assertTrue(any('草稿' in x for x in why) and any('机器人' in x for x in why) and any('不是这个评审成员的仓库' in x for x in why), why)

    def decisions(self, kind):
        p = Path(self.e.inst) / 'state' / 'decisions.jsonl'
        return [d for d in (json.loads(l) for l in p.read_text().splitlines() if l.strip()) if d.get('kind') == kind]

    def test_config_can_let_bots_in(self):
        self.t.T['review'] = {'skip_bots': False}
        self.fire(self.payload(login='dependabot[bot]')); self.assertEqual(len(self.tasks()), 1)

    def test_new_push_reviews_only_the_increment_and_force_push_reviews_all(self):
        self.fire(self.payload(head=self.shas[0]))
        a = self.tasks()[0]
        self.t.update(a['id'], status='done', _force=True); self.t._mod('review').post(self.me, self.t.load(a['id']), '没发现问题')   # 评完记下评到 shas[0]
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0]))
        b = sorted(self.tasks(), key=lambda x: x['id'])[-1]
        self.assertNotEqual(b['id'], a['id']); self.assertEqual(b['review']['from'], self.shas[0])
        self.assertIn(f'git diff {self.shas[0]}..HEAD', b['brief']); self.assertNotIn('origin/main...HEAD', b['brief'])
        self.t.update(b['id'], status='done', _force=True); self.t._mod('review').post(self.me, self.t.load(b['id']), '没发现问题')
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0])); self.assertEqual(len(self.tasks()), 2, '这个提交评过了，不重评')
        gone = 'f' * 40   # 强推：上次评过的提交已经不在
        d = self.t._mod('review').load(self.me); d[f'{SLUG}#7']['head'] = gone
        self.t.fsio.write_json(str(Path(self.e.inst) / 'state' / 'pr-reviews.json'), d)
        self.fire(self.payload('synchronize', head=self.shas[2], before=gone))
        c = sorted(self.tasks(), key=lambda x: x['id'])[-1]
        self.assertEqual(c['review']['from'], ''); self.assertIn('origin/main...HEAD', c['brief']); self.assertIn('强推', c['brief'])

    def test_first_review_never_completed_means_next_push_reviews_everything(self):
        """上一次评审没评完（没记过评到哪个提交）：下一次推送评全部，不能只评 before..after 把底子漏掉。"""
        self.fire(self.payload(head=self.shas[0])); a = self.tasks()[0]
        self.t.update(a['id'], status='cancelled', _force=True)
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0]))
        b = sorted(self.tasks(), key=lambda x: x['id'])[-1]
        self.assertNotEqual(b['id'], a['id']); self.assertEqual(b['review']['from'], ''); self.assertIn('origin/main...HEAD', b['brief'])

    def test_push_while_reviewing_waits_then_reviews_latest_increment(self):
        self.fire(self.payload(head=self.shas[0])); a = self.tasks()[0]
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0]))
        self.assertEqual(len(self.tasks()), 1, '上一轮没评完，不并行评第二轮')
        self.t.update(a['id'], status='done', _force=True); self.t._mod('review').post(self.me, self.t.load(a['id']), '意见')
        ts = sorted(self.tasks(), key=lambda x: x['id']); self.assertEqual(len(ts), 2)
        self.assertEqual((ts[1]['review']['from'], ts[1]['review']['head']), (self.shas[0], self.shas[1]), '评完那轮接着评最新的增量')


class ReviewMemberTest(ReviewBase):
    def test_reviewer_member_rules(self):
        m = self.M.get(self.me, '评审员')
        self.assertEqual((m['template'], m['role'], m['agent'], m['model']), ('评审', '评审', 'devin', 'swe-2-1-max'), '评审用 Devin：默认免费的 swe-2-1-max，不是模板里 Claude 的 opus')
        ok, msg = self.M.command(self.me, 'member', dict(do='add', name='老评审', repo=str(self.e.repo), template='评审', intro='x', objective='y'), self.ctx)
        self.assertEqual(self.M.get(self.me, '老评审')['model'], 'opus', 'Claude 的评审成员照旧')
        ok, msg = self.M.command(self.me, 'trigger', dict(do='add', member='评审员', source='plain', text=''), self.ctx)
        self.assertFalse(ok); self.assertIn('github', msg)

    def test_devin_runs_review_agent_for_review_role_only(self):
        ag = self.t.agents.Devin({'model': 'swe-2-1-max', 'bin': '/x/devin'})
        self.assertIn('--agent-type', ag._cmd('/c/devin/config.json', 'swe-2-1-max', '', '/e', review=True)); self.assertIn('review', ag._cmd('/c/devin/config.json', 'swe-2-1-max', '', '/e', review=True))
        self.assertNotIn('--agent-type', ag._cmd('/c/devin/config.json', 'swe-2-1-max', '', '/e'))


class ReviewPostTest(ReviewBase):
    def action(self, danger='', script=None):
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True)
        self.out = self.e.work / 'gh-called.txt'
        script = script or f'printf "%s|%s|" "$ACT_REPO" "$ACT_PR" > {self.out}; cat "$ACT_FILE" >> {self.out}'
        (d / 'pr-review.json').write_text(json.dumps({'script': script, 'params': {'repo': r'[\w.-]+/[\w.-]+', 'pr': '[0-9]{1,7}', 'file': r'/[\w./ -]{1,300}\.md'}, 'danger': danger}))

    def done_task(self):
        self.fire(self.payload()); return self.t.load(self.tasks()[0]['id'])

    def test_comment_goes_through_registered_action_with_values_in_env_only(self):
        self.action()
        t = self.done_task()
        said = self.t._mod('review').post(self.me, t, '结论：有问题\n"; touch /tmp/pwned #\n$(whoami) token=ghp_abcdefghijk1234')
        self.assertIn('pr-review', said)
        txt = self.out.read_text()
        self.assertTrue(txt.startswith(f'{SLUG}|7|结论：有问题'), txt)
        self.assertIn('"; touch /tmp/pwned #', txt); self.assertIn('$(whoami)', txt); self.assertNotIn('ghp_abcdefghijk1234', txt); self.assertIn('自动评审', txt)
        self.assertEqual(self.t._mod('review').load(self.me)[f'{SLUG}#7']['head'], self.shas[0], '记下评到哪个提交')
        self.assertFalse(os.path.exists('/tmp/pwned'))

    def test_not_registered_does_not_post_but_still_records(self):
        t = self.done_task()
        said = self.t._mod('review').post(self.me, t, '意见')
        self.assertIn('没贴到', said); self.assertIn('actions/_pr-review.json', said)
        self.assertTrue(any(d.get('pr') == f'{SLUG}#7' for d in self.decisions('评审没发出')))

    def test_dangerous_action_waits_for_owner_unless_member_approved(self):
        self.action(danger='对外')
        t = self.done_task()
        said = self.t._mod('review').post(self.me, t, '意见')
        self.assertFalse(self.out.exists(), '没批的成员：不直接发，发权限请求'); self.assertIn('权限请求', said)
        reqs = [r for r in self.t._mod('perms').load(self.me)['reqs'] if r['exec']['type'] == 'act']
        self.assertEqual(len(reqs), 1)
        self.t.update(t['id'], status='done', _force=True)
        n_ev, n_tasks = len(self.t.events(t['id'])), len(self.t.all_tasks())
        self.b.perm_command(self.e.ev(f"/allow {reqs[0]['id']}"), f"/allow {reqs[0]['id']}", True)   # 主人点允许：服务执行动作，贴一次
        self.assertTrue(self.out.exists()); first = self.out.read_text(); self.assertIn('意见', first)
        self.e.tick(); self.e.tick()
        self.assertEqual(self.out.read_text(), first, '只贴一次')
        self.assertEqual((self.t.load(t['id'])['status'], len(self.t.all_tasks())), ('done', n_tasks), '批准的结果进评审任务的收件箱，不叫醒它再评一轮、不另起任务')
        self.assertEqual(len([r for r in self.t._mod('perms').load(self.me)['reqs'] if r['exec']['type'] == 'act']), 1, '没有第二个权限请求')

    def test_member_with_approved_action_posts_directly(self):
        self.action(danger='对外')
        d = self.M.load(self.me); d['members']['评审员']['approved'] = {'actions': ['pr-review'], 'agent': 'devin'}; self.M.save(self.me, d)
        t = self.done_task()
        said = self.t._mod('review').post(self.me, t, '意见2')
        self.assertTrue(self.out.exists(), said); self.assertIn('意见2', self.out.read_text())
        self.assertEqual([r for r in self.t._mod('perms').load(self.me)['reqs'] if r['exec']['type'] == 'act'], [], '成员已获批这个动作：不再问主人')

    def decisions(self, kind):
        p = Path(self.e.inst) / 'state' / 'decisions.jsonl'
        return [d for d in (json.loads(l) for l in p.read_text().splitlines() if l.strip()) if d.get('kind') == kind]


if __name__ == '__main__':
    unittest.main()
