"""本机装好的智能体命令行（agy、devin）自动发现：不用在实例配置里写一段就能用；/agents models 列出各家模型和思考档；
/agents default 由主人定模型；没选模型、被关掉、没装、没登录的，在主控、成员、任务各层都被拒绝并说明怎么办。

Input:  test_ops_cmds.Harness 的临时实例；假的 agy、devin 是临时目录里的 Python 脚本，放在 PATH 最前面，每次被调用的参数记在 calls.jsonl；命令走 IM 斜杠命令和真的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，内容全是虚构的；不联网，不跑真的 agy、devin、claude
"""
import json, os, re, stat, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_ops_cmds_b as OB  # noqa: E402

FAKE = '''#!%(py)s
import json, os, sys
D = %(dir)r
n = os.path.basename(sys.argv[0]); a = sys.argv[1:]
open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps({'prog': n, 'argv': a}) + '\\n')
def rd(f):
    p = os.path.join(D, f)
    return open(p).read() if os.path.exists(p) else None
if a[:1] == ['--version']: print(n + ' 1.0.0'); sys.exit(0)
if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox'); sys.exit(0)
if n == 'agy' and a == ['models']:
    if rd('agy.fail') is not None: sys.stderr.write(rd('agy.fail')); sys.exit(1)
    print('Fetching available models...'); sys.stdout.write(rd('agy.models') or ''); sys.exit(0)
if n == 'devin' and a[:2] == ['models', 'list']: sys.stdout.write(rd('devin.models') or ''); sys.exit(0)
if n == 'devin' and a[:2] == ['auth', 'status']: sys.stdout.write(rd('devin.auth') or 'Not logged in\\n'); sys.exit(0)
sys.exit(0)
'''
AGY_MODELS = ''.join(f'{i}\t{label}\n' for i, label in (
    ('gemini-4-neon-high', 'Gemini 4 Neon (High)'), ('gemini-4-neon-low', 'Gemini 4 Neon (Low)'),
    ('gemini-4-hydrogen-high', 'Gemini 4 Hydrogen (High)'), ('gemini-4-hydrogen-low', 'Gemini 4 Hydrogen (Low)')))
AGY_IDS = ('gemini-4-neon-high', 'gemini-4-neon-low', 'gemini-4-hydrogen-high', 'gemini-4-hydrogen-low')
DEVIN_MODELS = '''Available models (57 families)

SWE-2.1 (swe-2.1)
  swe-2-1-max                                                                SWE-2.1 Max  [262K context, Free]
  swe-2-1-max-lightning                                                      SWE-2.1 Ultrafast Max  [262K context, $5 / 1M Input · $0.5 / 1M Cached input · $25 / 1M Output]

SWE-2 (swe-2)
  aliases: swe
  swe-2-high                                                                 SWE-2 High  [262K context, Free]
'''
# 长清单：14 个付费排在前面，3 个免费排在后面，共 17 个
LONG_DEVIN = 'Available models (17 families)\n\n' + ''.join(
    f'Fam{i} (fam{i})\n  paid-model-{i:02d}                    Paid {i}  [100K context, $5 / 1M Input · $25 / 1M Output]\n\n' for i in range(1, 15)
) + ''.join(f'Free{i} (free{i})\n  free-model-{i}                    Free {i}  [100K context, Free]\n\n' for i in range(1, 4))
OWNER_ONLY = 'x'


class Disc(OC.Harness):
    def run_cmd(self, args, stdin='', **env):
        import subprocess
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *args], input=stdin, capture_output=True, text=True,
                           env=self.e.clean_env(**env), timeout=60)
        self.outs.append(r); return r

    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-disc-')); self.addCleanup(lambda: __import__('shutil').rmtree(self.fdir, ignore_errors=True))
        for n in ('agy', 'devin'):
            p = self.fdir / n
            p.write_text(FAKE % {'py': sys.executable, 'dir': str(self.fdir)}); p.chmod(0o755)
        (self.fdir / 'agy.models').write_text(AGY_MODELS)
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        new_path = f'{self.fdir}:{os.environ["PATH"]}'
        old = os.environ['PATH']; os.environ['PATH'] = new_path; self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = new_path
        self.set_agents({})   # 默认：实例配置里 agy、devin 都没写；靠发现

    # ---- 夹具 ----
    def set_agents(self, agents):
        """改这个临时实例的 tasks.agents（磁盘上的 config.json 和进程内的配置同步改）。"""
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8')); cfg['tasks']['agents'] = json.loads(json.dumps(agents))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.t.T['agents'] = json.loads(json.dumps(agents))

    def cmd(self, text, **kw): return self.b.service_command(dict(self.e.ev(text), **kw))
    def remove(self, n): (self.fdir / n).unlink()
    def calls(self, prog, *sub):
        rows = [json.loads(l) for l in (self.fdir / 'calls.jsonl').read_text().splitlines()] if (self.fdir / 'calls.jsonl').exists() else []
        return [r for r in rows if r['prog'] == prog and r['argv'][:len(sub)] == list(sub)]
    def n_list(self, prog): return len(self.calls(prog, 'models', 'list') if prog == 'devin' else self.calls(prog, 'models'))
    def cfg_bytes(self): return (self.e.inst / 'config.json').read_bytes()

    def say_cmd(self, args, stdin='做\n已核实: 读过\n边界: 无\n验收: true\n交回: 输出'):
        """项目主负责人在它自己的任务里跑这条 tasks.py 命令（真子进程），返回服务回给它的回执文字。"""
        lead = self.e.lead_task() or self.e.wake_lead()
        self.b.grant(os.getpid(), {'task': lead['id']})
        try: r = self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())
        return r.stdout + r.stderr
    def dispatch(self, agent):
        self.say_cmd(*OB.plan())   # 5.0：项目有闸门，先登记方案再派
        return self.say_cmd(*OB.dispatch(self.e.repo, extra=('--agent', agent)))
    def fresh_name(self):
        """每次都给一个没用过的成员名：名字一存在（含退场的）就拒绝，撞名测到的不是想测的东西。"""
        self._n = getattr(self, '_n', 0) + 1
        return f'Zed{self._n}'
    def member_set(self, agent):
        name = self.fresh_name()
        self.say_cmd(['member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', '测', '--objective', '测'])
        return self.say_cmd(['member', '--do', 'set', '--name', name, '--agent', agent])
    def member_add(self, agent):
        return self.say_cmd(['member', '--do', 'add', '--name', self.fresh_name(), '--agent', agent, '--repo', str(self.e.repo), '--intro', '测', '--objective', '测'])

    def assert_refused_needs_default(self, out, agent='agy', ids=AGY_IDS):
        self.assertIn(f'/agents default {agent}', out, out)
        self.assertGreaterEqual(sum(1 for i in ids if i in out), 3, '至少列 3 个可选模型名：' + out)

    # ---- 发现 + /agents models ----
    def test_discovered_agy_is_listed_without_config(self):
        """发现：配置里没写 agy，PATH 里有，/agents models 列出它的模型标识；主人还没定模型，明说还没选。"""
        out = self.cmd('/agents models')
        for i in AGY_IDS: self.assertIn(i, out, out)
        self.assertIn('还没选模型', out, out)
        self.assertEqual(self.e.streams, [], '服务直接答，不调用模型')

    def test_discovered_devin_lists_models_free_first_and_paid_marked(self):
        """模型清单：devin 已登录时列出模型；免费的排在付费的前面，付费的标“付费”。"""
        out = self.cmd('/agents models devin')
        for i in ('swe-2-1-max', 'swe-2-1-max-lightning', 'swe-2-high'): self.assertIn(i, out, out)
        self.assertIn('付费', out, out)
        self.assertLess(out.index('swe-2-high'), out.index('swe-2-1-max-lightning'), '免费的排前面：' + out)

    def test_owner_only(self):
        """只有主人能用 /agents models、/agents default、/agents refresh。"""
        for t in ('/agents models', '/agents default agy gemini-4-neon-high', '/agents refresh'):
            out = self.cmd(t, sender_id=A.MATE)
            self.assertNotIn('gemini-4-neon-high', out.replace('/agents default agy gemini-4-neon-high', ''), out)
        self.assertEqual(self.n_list('agy'), 0, '非主人的命令不触发查清单')
        self.assertNotIn('agy', json.dumps(self.state_chosen(), ensure_ascii=False))

    def state_chosen(self):
        """主人定的模型存在实例 state 里：把 state 目录下所有 json 读出来给“没存进去”的断言用。"""
        return {str(p): p.read_text(encoding='utf-8', errors='ignore') for p in (self.e.inst / 'state').rglob('*.json') if 'agents' in p.name or 'default' in p.name}

    def test_long_list_shows_first_12_with_total_free_first(self):
        """清单超过 12 个：总览只列前 12 个并写总数，免费的排前面；/agents models 名字 给完整清单。"""
        (self.fdir / 'devin.models').write_text(LONG_DEVIN)
        out = self.cmd('/agents models')
        self.assertIn('17', out, out)
        for i in (1, 2, 3): self.assertIn(f'free-model-{i}', out, out)
        self.assertIn('paid-model-09', out); self.assertNotIn('paid-model-14', out, '总览只列前 12 个')
        full = self.cmd('/agents models devin')
        for i in range(1, 15): self.assertIn(f'paid-model-{i:02d}', full)
        for i in (1, 2, 3): self.assertIn(f'free-model-{i}', full)

    def test_agy_not_working_says_why_with_output_tail(self):
        """用不了：agy models 退出码非 0，列明“装了但用不了”，把输出末尾带给主人；它的模型不当作可选。"""
        (self.fdir / 'agy.fail').write_text('error: quota exhausted zz-boom-7\n')
        out = self.cmd('/agents models')
        self.assertIn('zz-boom-7', out, out)
        self.assertNotIn('gemini-4-neon-high', out, out)

    def test_devin_not_logged_in(self):
        """没登录：devin auth status 不以 Logged in 开头，列明没登录，不列它的模型。"""
        (self.fdir / 'devin.auth').write_text('Not logged in. Run devin auth login\n')
        out = self.cmd('/agents models')
        self.assertIn('登录', out, out)
        self.assertNotIn('swe-2-high', out, out)

    def test_not_installed(self):
        """没装：PATH 里没有 devin，列明没装。"""
        self.remove('devin')
        out = self.cmd('/agents models')
        self.assertIn('devin', out.lower()); self.assertIn('没装', out, out)
        self.assertNotIn('swe-2-high', out)

    def test_disabled_is_listed_as_off_and_never_queried(self):
        """关掉：配置写 agy:false，列明主人关掉了，不查它的模型清单，也不列它的模型。"""
        self.set_agents({'agy': False})
        out = self.cmd('/agents models')
        self.assertIn('关', out, out)
        self.assertNotIn('gemini-4-neon-high', out, out)
        self.assertEqual(self.n_list('agy'), 0)

    # ---- 缓存和刷新 ----
    def test_list_is_cached_and_refresh_requeries(self):
        """清单存 24 小时内不重查；/agents refresh 重查，新清单生效。"""
        self.cmd('/agents models')
        a, d = self.n_list('agy'), self.n_list('devin')
        self.assertGreaterEqual(a, 1); self.assertGreaterEqual(d, 1)
        (self.fdir / 'agy.models').write_text(AGY_MODELS + 'gemini-4-brand-new\tBrand New\n')
        out = self.cmd('/agents models')
        self.assertEqual((self.n_list('agy'), self.n_list('devin')), (a, d), '24 小时内不重查')
        self.assertNotIn('gemini-4-brand-new', out)
        self.cmd('/agents refresh')
        self.assertGreater(self.n_list('agy'), a); self.assertGreater(self.n_list('devin'), d)
        self.assertIn('gemini-4-brand-new', self.cmd('/agents models agy'))

    def test_list_is_stored_in_instance_state(self):
        """清单存在实例的 state 目录里，不存别处。"""
        self.cmd('/agents models')
        hits = [p for p in (self.e.inst / 'state').rglob('*') if p.is_file() and 'gemini-4-neon-high' in p.read_text(encoding='utf-8', errors='ignore')]
        self.assertTrue(hits, '实例 state 里找不到清单')

    # ---- /agents default ----
    def test_default_rejects_model_not_in_list_and_lists_options(self):
        """模型不在清单里：拒绝，列出几个可选的；没存下来，/model 照旧被拒。"""
        before = self.cfg_bytes()
        out = self.cmd('/agents default agy not-a-model')
        self.assertGreaterEqual(sum(1 for i in AGY_IDS if i in out), 2, out)
        self.assertEqual(self.cfg_bytes(), before)
        self.assertIn('/agents default agy', self.cmd('/model 主控 agy'), '没定下来，/model 照旧要求先选')

    def test_default_saves_to_state_not_config_and_unlocks_model_cmd(self):
        """定下来：存实例 state，不改 config.json；之后 /agents models 显示它，/model 主控 agy 回执写具体模型名。"""
        before = self.cfg_bytes()
        out = self.cmd('/agents default agy gemini-4-neon-high')
        self.assertIn('gemini-4-neon-high', out, out)
        self.assertEqual(self.cfg_bytes(), before, '不改 config.json')
        self.assertNotIn('还没选模型', self.cmd('/agents models agy'))
        m = self.cmd('/model 主控 agy')
        self.assertIn('gemini-4-neon-high', m, m); self.assertNotIn('/agents default', m)
        self.assertNotIn('默认模型', m)

    def test_default_with_effort(self):
        """/agents default 名字 模型 思考档：一起定下。"""
        out = self.cmd('/agents default agy gemini-4-neon-high high')
        self.assertIn('gemini-4-neon-high', out, out); self.assertIn('high', out, out)

    def test_default_devin_may_be_paid_when_owner_picks(self):
        """选哪个是主人的事：主人点名付费模型也照定；产品自己不挑付费的。"""
        out = self.cmd('/agents default devin swe-2-1-max-lightning')
        self.assertIn('swe-2-1-max-lightning', out, out)
        self.assertIn('swe-2-1-max-lightning', self.cmd('/model 主控 devin'))

    def test_default_not_picked_automatically(self):
        """产品不替主人挑模型：没定时 /agents models 里 devin 也是“还没选模型”，且 /model 要求先选。"""
        out = self.cmd('/agents models devin')
        self.assertIn('还没选模型', out, out)
        self.assertIn('/agents default devin', self.cmd('/model 主控 devin'))

    def test_config_model_wins_over_default(self):
        """配置里已经写了 model 的，以配置为准：回话说明；/model 显示的还是配置里的模型。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy'), 'model': 'gemini-4-hydrogen-low'}})
        out = self.cmd('/agents default agy gemini-4-neon-high')
        self.assertIn('以它为准', out, out)
        m = self.cmd('/model 主控 agy')
        self.assertIn('gemini-4-hydrogen-low', m, m); self.assertNotIn('gemini-4-neon-high', m)

    # ---- 使用：IM /model、成员、任务 ----
    def test_model_ctrl_refused_without_default_lists_options(self):
        """/model 主控 agy：装了但没选模型，拒绝，写明 /agents default agy <模型>，列至少 3 个可选。"""
        self.assert_refused_needs_default(self.cmd('/model 主控 agy'))

    def test_member_set_and_add_refused_without_default(self):
        """member --do set / add --agent agy：没选模型拒绝，写明怎么定并列可选模型。"""
        self.assert_refused_needs_default(self.member_set('agy'))
        self.assert_refused_needs_default(self.member_add('agy'))

    def test_dispatch_refused_without_default(self):
        """dispatch --agent agy：没选模型拒绝，写明怎么定并列可选模型；一个任务也没建。"""
        self.assert_refused_needs_default(self.dispatch('agy'))
        self.assertEqual(self.new(), [])

    def test_all_layers_accept_after_default(self):
        """定了之后：成员、任务两层都放行（回执 ok），任务真派给 agy，不是悄悄换成 Claude。"""
        self.cmd('/agents default agy gemini-4-neon-high')
        out = self.member_set('agy'); self.assertIn('"ok": true', out, out)
        out = self.member_add('agy'); self.assertIn('"ok": true', out, out)
        out = self.dispatch('agy'); self.assertIn('"ok": true', out, out); self.assertNotIn('/agents default', out)
        self.assertEqual([t.get('agent') for t in self.new()], ['agy'])

    def launched_model(self):
        """任务派出来之后真起一次程序，返回命令行里 --model 后面那个值。"""
        ts = self.new(); self.assertTrue(ts, 'dispatch 应当建出任务')
        self.assertEqual(ts[-1].get('agent'), 'agy', '任务应当派给 agy，不是悄悄换成 Claude')
        self.t.update(ts[-1]['id'], status='running', turn=1, _force=True)
        try: self.t.run(ts[-1]['id'])
        except Exception: pass   # 假 agy 不说话，任务跑不成；这里只看它被怎么调用
        runs = [c for c in self.calls('agy') if c['argv'] and c['argv'][0] not in ('models', '--version', '--help')]
        self.assertTrue(runs, '起任务应当调用 agy')
        argv = runs[0]['argv']; self.assertIn('--model', argv)
        return argv[argv.index('--model') + 1]

    def test_dispatched_task_launches_with_chosen_model(self):
        """真正起程序时命令行里带的是主人用 /agents default 定下的那个模型。"""
        self.cmd('/agents default agy gemini-4-hydrogen-high')
        self.dispatch('agy')
        self.assertEqual(self.launched_model(), 'gemini-4-hydrogen-high')

    def test_configured_agy_launches_with_config_model(self):
        """回归：配置写全的 agy，起程序带配置里的模型（行为不变）。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy'), 'model': 'gemini-4-neon-low', 'repos': [str(self.e.repo)]}})
        self.dispatch('agy')
        self.assertEqual(self.launched_model(), 'gemini-4-neon-low')

    def test_disabled_refused_everywhere_and_says_off(self):
        """关掉的：/model、member、dispatch 都拒绝，回话说是主人关掉了；不要求去 /agents default。"""
        self.set_agents({'agy': False})
        self.cmd('/agents default agy gemini-4-neon-high')
        for out in (self.cmd('/model 主控 agy'), self.member_set('agy'), self.dispatch('agy')):
            self.assertIn('关', out, out); self.assertNotIn('gemini-4-neon-high', out.replace('/agents default agy gemini-4-neon-high', ''))

    def test_not_installed_refused_everywhere_and_says_so(self):
        """没装的 devin：/model、member、dispatch 都拒绝，回话说没装。"""
        self.remove('devin')
        for out in (self.cmd('/model 主控 devin'), self.member_set('devin'), self.dispatch('devin')):
            self.assertIn('没装', out, out)

    def test_not_logged_in_refused_everywhere_and_says_so(self):
        """没登录的 devin：/model、member、dispatch 都拒绝，回话说没登录，不是“没选模型”。"""
        (self.fdir / 'devin.auth').write_text('Not logged in\n')
        for out in (self.cmd('/model 主控 devin'), self.member_set('devin'), self.dispatch('devin')):
            self.assertIn('登录', out, out); self.assertNotIn('swe-2-high', out)

    def test_agy_broken_refused_even_after_default_chosen(self):
        """agy 用不了（models 退出码非 0）：就算定过模型也不算可用，/model 拒绝并带出错误输出。"""
        self.cmd('/agents default agy gemini-4-neon-high')
        (self.fdir / 'agy.fail').write_text('error: broken zz-boom-9\n')
        self.cmd('/agents refresh')
        out = self.cmd('/model 主控 agy')
        self.assertIn('zz-boom-9', out, out)

    # ---- 不变的 ----
    def test_fully_configured_instance_behaves_as_before(self):
        """回归：配置里 agy、devin 都写全了（带 bin 和 model）：不用 /agents default，/model 回执写配置里的模型，成员、任务不要求选模型。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy'), 'model': 'gemini-4-hydrogen-low', 'repos': [str(self.e.repo)]},
                         'devin': {'bin': str(self.fdir / 'devin'), 'model': 'swe-2-high', 'repos': [str(self.e.repo)]}})
        for name, model in (('agy', 'gemini-4-hydrogen-low'), ('devin', 'swe-2-high')):
            m = self.cmd(f'/model 主控 {name}')
            self.assertIn(model, m, m); self.assertNotIn('/agents default', m)
            self.assertNotIn('/agents default', self.member_set(name))
            self.assertNotIn('/agents default', self.dispatch(name))

    def test_claude_unchanged(self):
        """回归：Claude 不受影响：/model 主控 opus 照常，不要求 /agents default。"""
        out = self.cmd('/model 主控 opus')
        self.assertNotIn('/agents default', out, out)
        self.assertNotIn('/agents default', self.dispatch('claude'))

    def test_old_agents_commands_unchanged(self):
        """回归：/agents、/agents update、/agents resume 照旧：/agents 讲版本和用法，不列模型清单。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy'), 'model': 'gemini-4-hydrogen-low'}})
        out = self.cmd('/agents')
        self.assertIn('/agents', out, out)
        self.assertNotIn('gemini-4-neon-high', out); self.assertNotIn('还没选模型', out)
        self.assertIn('只有', self.cmd('/agents update agy', sender_id=A.MATE))
        self.assertTrue(self.cmd('/agents resume agy'))


if __name__ == '__main__':
    unittest.main()
