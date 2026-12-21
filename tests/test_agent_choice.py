"""智能体可用清单和按顺序选用：两条只读服务命令、状态×仓库×顺序矩阵、模型覆盖规则、绝不触发探测。

Input:  test_agents.DiscoverBase 的临时实例和假 agy/devin；清单缓存直接写在实例 state 里
Output: unittest 结果
Pos:    app/agents.py available/resolve_choice、app/ops.py 和 tasks.py agents 命令的行为测试；不联网，不跑真的智能体
"""
import copy
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_agents as TA  # noqa: E402

STATUSES = ('ok', 'disabled', 'not_installed', 'not_configured', 'missing_config', 'not_logged_in', 'unusable', 'no_model', 'paused', 'not_ready', 'config_error')


def row(mid, free=False, paid=False):
    return {'id': mid, 'name': mid, 'free': free, 'paid': paid, 'detail': 'Free' if free else ('$5 / 1M Input' if paid else '')}


class ChoiceBase(TA.DiscoverBase):
    def setUp(self):
        super().setUp()
        self.t.members.psave(self.t._me(), {'proj': {'repo': str(self.e.repo)}})
        self.set_agents({})
        self.seed_catalog()

    def seed_catalog(self, agy_default='gemini-4-neon-high', devin_default='swe-2-1-max', entries=None, defaults=None):
        efforts = ['low', 'medium', 'high', 'xhigh', 'max']
        d = {'agents': {
            'agy': {'checked': time.time(), 'ok': True, 'login': None, 'program': str(self.dir / 'agy'), 'efforts': efforts,
                    'models': [row('gemini-4-neon-high'), row('gemini-4-neon-low'), row('gemini-4-hydrogen-high')]},
            'devin': {'checked': time.time(), 'ok': True, 'login': True, 'program': str(self.dir / 'devin'), 'efforts': efforts,
                      'models': [row('swe-2-1-max', free=True), row('swe-2-1-max-lightning', paid=True)]}},
            'defaults': {}}
        for name, model in (('agy', agy_default), ('devin', devin_default)):
            if model: d['defaults'][name] = {'model': model, 'effort': '', 'ts': time.time()}
        for name, ent in (entries or {}).items(): d['agents'][name] = ent
        if defaults is not None: d['defaults'] = defaults
        self.write_cat(json.dumps(d, ensure_ascii=False))

    def set_agents(self, agents):
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8')); cfg['tasks']['agents'] = copy.deepcopy(agents)
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.t.T['agents'] = copy.deepcopy(agents)

    def run_agents(self, *args):
        env = self.e.clean_env(PATH=os.environ['PATH'])
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'agents', *args], capture_output=True, text=True, env=env, timeout=30)
        lines = r.stdout.strip().splitlines()
        return r, json.loads(lines[-1]) if lines else {}

    def avail(self, repo=None):
        return {x['name']: x for x in self.t.agents.available(self.t._me(), repo)}

    def state_bytes(self):
        root = self.e.inst / 'state'
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()} if root.exists() else {}


class ListCommandTest(ChoiceBase):
    def test_list_shape_order_repo_filter_and_identical_receipts(self):
        self.set_agents({'agy': {'bin': str(self.dir / 'agy'), 'model': 'gemini-4-neon-high', 'repos': []},
                         'devin': {'bin': str(self.dir / 'devin'), 'model': 'swe-2-1-max', 'repos': [str(self.e.repo)]}})
        before = self.state_bytes()
        r1, x1 = self.run_agents('--do', 'list')
        r2, x2 = self.run_agents('--do', 'list')
        self.assertEqual(self.state_bytes(), before, 'agents 只读，不能改实例 state')
        self.assertEqual((r1.returncode, r1.stderr), (0, ''), r1.stdout + r1.stderr)
        self.assertEqual(r1.stdout, r2.stdout, '同样参数连续两次回执要逐字相同')
        self.assertEqual(x1, x2)
        self.assertEqual(set(x1), {'ok', 'agents'})
        self.assertEqual([x['name'] for x in x1['agents']], list(self.t.agents.AGENTS))
        for x in x1['agents']:
            self.assertEqual(set(x), {'name', 'label', 'usable', 'status', 'why', 'model', 'effort', 'billing', 'in_repo', 'caps'})
            self.assertEqual(set(x['caps']), {'oneshot', 'structured_output', 'resume', 'compact', 'budget', 'cloud_control', 'terminal_handoff', 'quota', 'no_tools'})   # text_stream、shell_qualifier 是内部能力，不进对外清单
            self.assertTrue(all(isinstance(v, bool) for v in x['caps'].values()), x)
            self.assertTrue(x['in_repo'])
        got = {x['name']: x for x in x1['agents']}
        self.assertEqual((got['claude']['usable'], got['claude']['status'], got['claude']['billing']), (True, 'ok', ''))
        self.assertEqual((got['agy']['status'], got['agy']['model'], got['agy']['billing']), ('ok', 'gemini-4-neon-high', 'subscription'))
        self.assertEqual((got['devin']['status'], got['devin']['model'], got['devin']['billing']), ('ok', 'swe-2-1-max', 'per_model'))

        r, x = self.run_agents('--do', 'list', '--repo', 'proj')
        got = {x['name']: x for x in x['agents']}
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(got['agy']['in_repo'], 'repos 空名单不参与判断：权限跟成员走，智能体不按仓库划')
        self.assertTrue(got['devin']['in_repo'])
        self.assertTrue(got['claude']['in_repo'])
        self.assertFalse((self.dir / 'calls.jsonl').exists(), '两条命令都不能执行假 CLI')

    def test_profile_statuses_appear_in_list(self):
        def st(name): return self.avail()[name]['status']
        self.assertEqual(st('pi'), 'not_configured')
        self.assertEqual(st('agy'), 'ok')
        self.set_agents({'agy': False}); self.assertEqual(st('agy'), 'disabled')
        self.set_agents({'agy': True}); self.assertEqual(st('agy'), 'config_error')
        self.set_agents({})
        os.rename(self.dir / 'agy', self.dir / 'agy-away'); self.assertEqual(st('agy'), 'not_installed')
        os.rename(self.dir / 'agy-away', self.dir / 'agy')
        pi = self.dir / 'pi'; pi.write_text('#!/bin/sh\nexit 0\n'); pi.chmod(0o755)
        self.set_agents({'pi': {'bin': str(pi), 'model': 'cheap/model-id'}}); self.assertEqual(st('pi'), 'missing_config')
        self.set_agents({})
        ent = {'checked': time.time(), 'ok': False, 'login': False, 'models': [], 'efforts': ['low'], 'error': ''}
        self.seed_catalog(entries={'devin': ent}); self.assertEqual(st('devin'), 'not_logged_in')
        ent = {'checked': time.time(), 'ok': False, 'login': None, 'models': [], 'efforts': ['low'], 'error': 'boom-x'}
        self.seed_catalog(entries={'agy': ent}); self.assertEqual(st('agy'), 'unusable')
        self.seed_catalog(agy_default=''); self.assertEqual(st('agy'), 'no_model')
        self.seed_catalog()
        st_dir = self.e.inst / 'state'; (st_dir / 'agents-versions.json').write_text(json.dumps({'agents': {'agy': {'paused': '自检没过'}}}), encoding='utf-8')
        self.assertEqual(st('agy'), 'paused')
        (st_dir / 'agents-versions.json').unlink()
        real_which = self.t.agents.shutil.which
        with mock.patch.object(self.t.agents.shutil, 'which', lambda x: None if x == 'bwrap' else real_which(x)):
            self.assertEqual(st('agy'), 'not_ready')

    def test_builtin_claude_honours_disabled_and_config_error(self):
        """内置 Claude 也是配置里的一家：tasks.agents.claude 写 false 就是关掉（usable=False，不参与缺省选择、不接自动交接），
        写了非法类型就是 config_error；不写这个键时跟以前完全一样（ok，还是缺省）。"""
        ag, me = self.t.agents, self.t._me()
        self.set_agents({})
        keep = ag.profile(me, 'claude', probe=False)
        self.assertEqual((keep['status'], keep['usable']), ('ok', True), '没配置就是原来的行为')
        self.assertEqual(ag.default_for(me, 'task_run')['agent'], 'claude')
        self.set_agents({'claude': False})
        off = ag.profile(me, 'claude', probe=False)
        self.assertEqual((off['status'], off['usable'], off['disabled']), ('disabled', False, True))
        self.assertIn('claude', off['why'])
        self.assertEqual(self.avail()['claude']['status'], 'disabled')
        self.assertNotEqual(ag.default_for(me, 'task_run')['agent'], 'claude', '关掉了就不能当缺省')
        self.assertFalse(ag.resolve_launch_model(me, 'claude')['ok'])
        self.set_agents({'claude': 'bad'})
        bad = ag.profile(me, 'claude', probe=False)
        self.assertEqual((bad['status'], bad['usable'], bad['config_error']), ('config_error', False, True))
        self.assertNotEqual(ag.default_for(me, 'task_run')['agent'], 'claude')
        self.assertFalse(ag.resolve_launch_model(me, 'claude')['ok'])

    def test_handover_choice_skips_disabled_claude(self):
        """交接时：已试过的 agy 和被禁用的 claude 都跳过，按 default_for 的顺序找下一家能用、没试过的。"""
        self.set_agents({'claude': False, 'agy': {'bin': str(self.dir / 'agy'), 'model': 'gemini-4-neon-high'},
                         'devin': {'bin': str(self.dir / 'devin'), 'model': 'swe-2-1-max'}})
        t = self.t.create(title='x', repo=str(self.e.repo), brief='b', status='running', turn=1, agent='agy', tried_agents=['agy'],
                          requester={'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True},
                          origin={'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_s'})
        choice, tried, cur = self.t.handover_choice(self.t.load(t['id']))
        self.assertTrue(choice['ok'], choice)
        self.assertNotIn(choice['agent'], ('agy', 'claude'), '试过的不再试，关掉的不能接手')
        self.assertEqual(choice['agent'], 'devin')
        self.assertEqual((cur, tried), ('agy', ['agy']))


class ChooseLogicTest(ChoiceBase):
    def fake_info(self, name, status, repos):
        cls = self.t.agents.AGENTS[name]
        conf = {'repos': repos, 'model': 'm-base', 'effort': 'low'}
        if name in ('zcode', 'pi'): conf['models'] = ['m-base']
        models = [row('m-base', free=True), row('m-other', free=True), row('m-paid', paid=True)] if cls.discover else []
        return {'name': name, 'label': cls.label, 'cls': cls, 'conf': conf, 'raw': conf, 'configured': True, 'disabled': status == 'disabled',
                'config_error': status == 'config_error', 'discovered': False, 'program': '/x/bin', 'installed': status != 'not_installed',
                'catalog': {}, 'models': models, 'efforts': ['low', 'high'], 'model': 'm-base' if status == 'ok' else '', 'effort': 'low' if status == 'ok' else '',
                'default_bad': '', 'model_source': 'config', 'config_locked': True, 'missing': [], 'paused': status == 'paused', 'ready': status != 'not_ready',
                'usable': status == 'ok', 'status': status, 'why': '' if status == 'ok' else 'why-' + status, 'catalog_stale': False, 'requerying': False}

    def choose_with_matrix(self, target, status, in_repo, position):
        infos = {}
        for n in self.t.agents.AGENTS: infos[n] = self.fake_info(n, 'disabled', ['/elsewhere'])
        infos[target] = self.fake_info(target, status, [str(self.e.repo)] if in_repo else ['/elsewhere'])
        filler = 'zcode' if target != 'zcode' else 'pi'
        infos[filler] = self.fake_info(filler, 'disabled', ['*'])
        def fake_profile(src, name, **kw): return dict(infos[name])
        with mock.patch.object(self.t.agents, 'profile', fake_profile):
            if position == 'prefer': return self.t.agents.resolve_choice(self.t._me(), target, repo='proj')
            return self.t.agents.resolve_choice(self.t._me(), filler, [target], repo='proj')

    def test_every_status_by_prefer_fallback_position(self):
        """每种状态、点名还是备选：结果只看状态。repos 名单写着本仓库还是别处（in_repo）不影响：权限跟成员走，智能体不按仓库划。"""
        for status in STATUSES:
            for in_repo in (True, False):
                for pos in ('prefer', 'fallback'):
                    target = 'agy'
                    with self.subTest(status=status, in_repo=in_repo, pos=pos):
                        r = self.choose_with_matrix(target, status, in_repo, pos)
                        mine = [x for x in r['tried'] if x['name'] == target]
                        self.assertEqual(len(mine), 1, r)
                        if status == 'ok':
                            self.assertTrue(r['ok'], r); self.assertEqual(r['agent'], target)
                            self.assertEqual(r['fell_back'], pos == 'fallback')
                            self.assertEqual(mine[0]['status'], 'ok')
                        else:
                            self.assertFalse(r['ok'], r)
                            self.assertEqual(mine[0]['status'], status, r)
                            self.assertIn(target, r['error'])

    def test_alias_duplicate_unknown_and_note(self):
        self.seed_catalog(agy_default='')
        r, x = self.run_agents('--do', 'choose', '--prefer', 'antigravity', '--fallback', 'agy,devin,agy')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(x['ok'], x)
        self.assertEqual(set(x), {'ok', 'agent', 'model', 'effort', 'recommended', 'fell_back', 'tried', 'note'})
        self.assertEqual((x['agent'], x['recommended'], x['fell_back']), ('devin', 'agy', True))
        self.assertEqual([t['name'] for t in x['tried']], ['agy', 'devin'], '别名按正式名字回；重复只试一次')
        self.assertTrue(all(set(t) == {'name', 'status', 'why'} for t in x['tried']))
        self.assertEqual(x['tried'][0]['status'], 'no_model')
        self.assertEqual(x['tried'][-1]['status'], 'ok')
        self.assertIn('推荐 agy，实际用 devin', x['note'])
        r, x = self.run_agents('--do', 'choose', '--prefer', 'nope', '--fallback', 'devin')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(set(x), {'ok', 'error', 'tried'})
        self.assertFalse(x['ok']); self.assertIn('nope', x['error']); self.assertEqual(x['tried'], [], '不认识的名字不能继续往后选')
        r, x = self.run_agents('--do', 'choose')
        self.assertEqual((r.returncode, x['ok']), (1, False)); self.assertIn('--prefer', x['error'])

    def test_model_override_rules_and_owner_default(self):
        r, x = self.run_agents('--do', 'choose', '--prefer', 'agy', '--model', 'agy=gemini-4-neon-low', '--effort', 'agy=high')
        self.assertTrue(x['ok'], x)
        self.assertEqual((x['agent'], x['model'], x['effort']), ('agy', 'gemini-4-neon-low', 'high'), '订阅制清单内模型可代办')
        r, x = self.run_agents('--do', 'choose', '--prefer', 'devin', '--model', 'devin=swe-2-1-max')
        self.assertTrue(x['ok'], x); self.assertEqual(x['model'], 'swe-2-1-max', '按模型计费但免费的模型可代办')
        for model, status in (('not-a-model', 'model_unknown'), ('swe-2-1-max-lightning', 'model_not_allowed')):
            with self.subTest(model=model):
                r, x = self.run_agents('--do', 'choose', '--prefer', 'devin', '--fallback', 'claude', '--model', 'devin=' + model)
                self.assertTrue(x['ok'], x); self.assertEqual(x['agent'], 'claude')
                self.assertEqual(x['tried'][0]['status'], status, x)
        self.seed_catalog(devin_default='swe-2-1-max-lightning')
        r, x = self.run_agents('--do', 'choose', '--prefer', 'devin', '--model', 'devin=swe-2-1-max-lightning')
        self.assertTrue(x['ok'], x); self.assertEqual(x['model'], 'swe-2-1-max-lightning', '主人已定的默认模型即使付费也接受')
        r, x = self.run_agents('--do', 'choose', '--prefer', 'claude', '--model', 'claude=not-a-model')
        self.assertFalse(x['ok'], x); self.assertEqual(x['tried'][0]['status'], 'model_unknown')

        pi = self.dir / 'pi'; pi.write_text('#!/bin/sh\nexit 0\n'); pi.chmod(0o755)
        cost0 = {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}
        cost1 = dict(cost0, input=1)
        models = [{'id': 'base', 'cost': cost1}, {'id': 'free', 'cost': cost0}, {'id': 'paid', 'cost': cost1}]
        self.set_agents({'pi': {'bin': str(pi), 'model': 'cheap/base', 'providers': {'cheap': {'models': models}}}})
        r, x = self.run_agents('--do', 'choose', '--prefer', 'pi', '--model', 'pi=cheap/free')
        self.assertTrue(x['ok'], x); self.assertEqual((x['agent'], x['model']), ('pi', 'cheap/free'), '配置清单里标明免费的模型可代办')
        r, x = self.run_agents('--do', 'choose', '--prefer', 'pi', '--fallback', 'claude', '--model', 'pi=cheap/paid')
        self.assertTrue(x['ok'], x); self.assertEqual(x['agent'], 'claude')
        self.assertEqual(x['tried'][0]['status'], 'model_not_allowed', '配置清单里的付费模型不能代办')

    def test_all_unavailable_error_lists_every_candidate(self):
        self.set_agents({'agy': False, 'devin': False})
        r, x = self.run_agents('--do', 'choose', '--prefer', 'agy', '--fallback', 'devin')
        self.assertEqual((r.returncode, x['ok']), (1, False))
        self.assertEqual([t['name'] for t in x['tried']], ['agy', 'devin'])
        self.assertTrue(all(t['status'] == 'disabled' for t in x['tried']), x)
        self.assertIn('agy', x['error']); self.assertIn('devin', x['error']); self.assertIn('关', x['error'])

    def test_docs_topic_and_command_help_are_registered(self):
        env = self.e.clean_env(PATH=os.environ['PATH'])
        for topic, want in (('智能体', 'agents --do choose'), ('agents', '谁能调')):
            r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'docs', topic], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr); self.assertIn(want, r.stdout, r.stdout)

    def test_outbox_service_path_returns_the_same_receipt_shape(self):
        wire = self.t._outbox_do({'id': 1, 'origin': {'key': 'x'}, 'requester': {}, 'title': '测'}, {'op': 'agents', 'do': 'list', 'rid': '0' * 32})
        x = json.loads(wire)
        self.assertTrue(x['ok'], x); self.assertIn('agents', x); self.assertNotIn('op', x)

    def test_commands_never_execute_agent_programs(self):
        marker = self.dir / 'probe-ran'
        script = '#!%s\nimport os\nopen(%r, "w").write("ran")\n' % (sys.executable, str(marker))
        for n in ('agy', 'devin'):
            p = self.dir / n; p.write_text(script); p.chmod(0o755)
        self.set_agents({'agy': {'bin': str(self.dir / 'agy'), 'model': 'gemini-4-neon-high'},
                         'devin': {'bin': str(self.dir / 'devin'), 'model': 'swe-2-1-max'}})
        r1, x1 = self.run_agents('--do', 'list')
        r2, x2 = self.run_agents('--do', 'choose', '--prefer', 'agy')
        self.assertTrue(x1['ok'] and x2['ok'], (x1, x2, r1.stderr, r2.stderr))
        self.assertFalse(marker.exists(), 'agents 两条命令触发了智能体程序')


if __name__ == '__main__':
    unittest.main()
