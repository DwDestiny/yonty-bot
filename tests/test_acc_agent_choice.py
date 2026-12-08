"""智能体可用清单和按顺序选用（模式包第 1 步）的验收测试：tasks.py agents --do list 列出登记表里每一家能不能用、为什么；
tasks.py agents --do choose 按 prefer、fallback 的顺序选第一家能用的，回执写清试过谁、有没有退到后备、给人看的一句话。两条命令都只读、不起智能体程序。

Input:  test_ops_cmds.Harness 的临时实例；假的 agy、devin 是临时目录里的 Python 脚本，放在 PATH 最前面，每次被执行都在 calls.jsonl 记一行；
        场景靠改实例配置（tasks.agents）、改假程序的清单和登录状态、主人的斜杠命令（/agents default、/agents refresh）造出来；命令走真的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按接口约定写、只走公开入口（服务命令和斜杠命令），内容全是虚构的；不联网，不跑真的 agy、devin、claude
"""
import json, os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC  # noqa: E402
from test_acc_agent_discover import FAKE, AGY_MODELS, DEVIN_MODELS  # noqa: E402

STATUSES = ('ok', 'disabled', 'not_installed', 'not_configured', 'missing_config', 'not_logged_in', 'unusable', 'no_model', 'paused', 'not_ready', 'config_error')
LIST_KEYS = {'name': str, 'label': str, 'usable': bool, 'status': str, 'why': str, 'model': str, 'effort': str, 'billing': str, 'in_repo': bool}
FREE, FREE2, PAID = 'swe-2-high', 'swe-2-1-max', 'swe-2-1-max-lightning'   # 假 devin 清单：两个免费、一个付费
AGY_A, AGY_B = 'gemini-4-neon-high', 'gemini-4-hydrogen-low'               # 假 agy 清单（订阅制）里的两个
NICK = {'claude': ('claude',), 'zcode': ('zcode',), 'agy': ('agy', 'antigravity'), 'pi': ('pi',), 'devin': ('devin',)}   # 给人看的话里可能写正式名字，也可能写显示名


class Choice(OC.Harness):
    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-choice-')); self.addCleanup(lambda: __import__('shutil').rmtree(self.fdir, ignore_errors=True))
        for n in ('agy', 'devin'):
            p = self.fdir / n
            p.write_text(FAKE % {'py': sys.executable, 'dir': str(self.fdir)}); p.chmod(0o755)
        (self.fdir / 'agy.models').write_text(AGY_MODELS)
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        new_path = f'{self.fdir}:{os.environ["PATH"]}'
        old = os.environ['PATH']; os.environ['PATH'] = new_path; self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = new_path
        self.set_agents({})   # 默认：实例配置里 agy、devin 都没写，靠发现；主人还没定模型
        self._tok = self._plain = None

    # ---- 夹具：造场景 ----
    def set_agents(self, agents):
        """改这个临时实例的 tasks.agents（磁盘上的 config.json 和进程内的配置同步改）。"""
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8')); cfg['tasks']['agents'] = json.loads(json.dumps(agents))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.t.T['agents'] = json.loads(json.dumps(agents))

    def cmd(self, text): return self.b.service_command(self.e.ev(text))   # 主人在私聊发的斜杠命令
    def requery(self):
        """主人发 /agents refresh：把各家的清单缓存查好。list、choose 只读这份缓存。"""
        self.cmd('/agents refresh')
    def ready(self, devin=FREE, agy=AGY_A):
        """agy、devin 都能用：主人用 /agents default 定了模型。"""
        self.assertIn(agy, self.cmd(f'/agents default agy {agy}'))
        self.assertIn(devin, self.cmd(f'/agents default devin {devin}'))
        self.requery()
    def not_logged_in(self): (self.fdir / 'devin.auth').write_text('Not logged in. Run devin auth login\n')
    def other_repo(self): return str(self.e.work / 'elsewhere')
    def cfg(self, name, model, repos=None):
        d = {'bin': str(self.fdir / name), 'model': model}
        if repos is not None: d['repos'] = repos
        return d

    def rows(self):
        f = self.fdir / 'calls.jsonl'
        return f.read_text().splitlines() if f.exists() else []

    def snap(self):
        """实例的状态目录、任务目录、配置文件现在的内容（只看普通文件的字节）。"""
        out = {'config.json': (self.e.inst / 'config.json').read_bytes()}
        for root in (self.e.inst / 'state', Path(self.t.T['root'])):
            for p in sorted(root.rglob('*')):
                if p.is_file() and not p.is_symlink(): out[str(p)] = p.read_bytes()
        return out

    # ---- 夹具：调服务命令 ----
    def lead(self): return self.e.lead_task() or self.e.wake_lead()
    def ask(self, args, who='lead'):
        """谁（lead 项目主负责人的任务、task 不属于成员的任务、chat 主控聊天那一轮）跑 python3 tasks.py agents --do …（真子进程）。
        返回回执（dict），原文留在 self.raw。回执必须是标准输出里的一行 JSON；这条命令期间假的 agy、devin 一次都不许被执行。"""
        args = ['agents', '--do', *args]
        if who == 'chat':
            self._tok = self._tok or self.b.box_open('p2p:oc_p', None)
            self.b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': self._tok})
            self.b.box_expect(self._tok, OC.bash('python3 tasks.py ' + ' '.join(args)))
        elif who == 'task':
            self._plain = self._plain or self.e.task()
            self.b.grant(os.getpid(), {'task': self._plain['id']})
        else:
            self.b.grant(os.getpid(), {'task': self.lead()['id']})
        before = self.rows()
        try: r = self.run_cmd(args)
        finally: self.b.ungrant(os.getpid())
        self.raw = r.stdout
        said = f'tasks.py {" ".join(args)} 的输出：{r.stdout!r} {r.stderr!r}'
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        if len(lines) != 1: self.fail('回执应当是标准输出里的一行 JSON。' + said)
        try: d = json.loads(lines[0])
        except ValueError: self.fail('回执不是 JSON。' + said)
        if not isinstance(d, dict) or not isinstance(d.get('ok'), bool): self.fail('回执应当是带 ok（true/false）的对象。' + said)
        self.assertEqual(self.rows()[len(before):], [], '这条命令不许起智能体程序：假的命令行程序被执行了')
        return d

    def listing(self, *extra, who='lead'):
        d = self.ask(['list', *extra], who)
        self.assertIs(d['ok'], True, d); self.assertIsInstance(d.get('agents'), list, d)
        for a in d['agents']:
            for k, typ in LIST_KEYS.items():
                self.assertIn(k, a, a); self.assertIsInstance(a[k], typ, f'{k}：{a}')
        return d['agents']
    def by_name(self, *extra):
        rows = self.listing(*extra)
        return {a['name']: a for a in rows}

    def choose(self, prefer, fallback='', *extra, who='lead'):
        args = ['choose', '--prefer', prefer] + (['--fallback', fallback] if fallback else []) + list(extra)
        d = self.ask(args, who)
        if d['ok'] or 'tried' in d: self.assertIsInstance(d.get('tried'), list, d)
        d.setdefault('tried', [])   # 名字不认识的失败回执，约定只说有 error，没说带不带 tried
        for t in d['tried']:
            for k in ('name', 'status', 'why'): self.assertIsInstance(t.get(k), str, f'tried 每一项都有 name、status、why：{d}')
        if d['ok']:
            for k in ('agent', 'model', 'effort', 'recommended', 'note'): self.assertIsInstance(d.get(k), str, f'{k}：{d}')
            self.assertIsInstance(d.get('fell_back'), bool, d)
        else:
            self.assertIsInstance(d.get('error'), str, d); self.assertTrue(d['error'].strip(), d)
            self.assertFalse(d.get('agent'), '失败的回执里不该有选中的智能体：' + str(d))
        return d
    @staticmethod
    def tried(d): return [(t['name'], t['status']) for t in d['tried']]
    def assert_names(self, text, *names):
        for n in names: self.assertTrue(any(x in text.lower() for x in NICK[n]), f'这句话里应当提到 {n}：{text}')

    def shown(self):
        """主人看到的（/agents models 的总览）：按显示顺序的名字，和每一家那一行字。"""
        text = self.cmd('/agents models')
        lines = {m.group(1): l for l in text.splitlines() if not l.startswith(' ') and (m := re.search(r'（([A-Za-z0-9_-]+)）：', l))}
        self.assertGreaterEqual(len(lines), 5, text)
        return list(lines), lines

    def assert_same_as_owner_sees(self, agents):
        """list 的 usable/status/why 和主人在 /agents models 里看到的是一回事：能用的那一行写“可用”，不能用的那一行写着同一句原因。"""
        order, lines = self.shown()
        self.assertEqual([a['name'] for a in agents], order, 'list 的顺序和 /agents 的显示顺序一致')
        for a in agents:
            line = lines[a['name']]
            self.assertIn(a['status'], STATUSES, a)
            self.assertEqual(a['usable'], a['status'] == 'ok', a)
            if a['usable']:
                self.assertEqual(a['why'], '', a); self.assertIn('可用', line, line)
                if a['model'] and a['name'] in ('agy', 'devin'): self.assertIn(a['model'], line, line)   # Claude 那一行不写模型
            else:
                self.assertTrue(a['why'].strip(), a); self.assertIn(a['why'], line, f'{a} 对不上主人看到的：{line}')

    # ================= list =================
    def test_list_covers_registry_in_fixed_order(self):
        """list 覆盖登记表里的每一家（含没配、不能用的），顺序固定：和 /agents 的显示顺序一致，场景怎么变、调几次都不变。"""
        self.requery()
        first = [a['name'] for a in self.listing()]
        self.assertEqual(len(first), len(set(first)), first)
        for n in ('claude', 'zcode', 'agy', 'pi', 'devin'): self.assertIn(n, first)
        self.assertEqual([a['name'] for a in self.listing()], first, '再调一次顺序不变')
        self.assertEqual([a['name'] for a in self.listing('--repo', 'proj')], first, '带 --repo 顺序不变')
        self.set_agents({'agy': False}); (self.fdir / 'devin').unlink(); self.requery()
        self.assertEqual([a['name'] for a in self.listing()], first, '有的关掉、有的没装，顺序还是那个')
        self.assertEqual(first, self.shown()[0], '和 /agents 的显示顺序一致')

    def test_list_no_model_until_owner_picks(self):
        """装好、登录了、主人还没定模型：agy、devin 是 no_model，不可用，model 是空串；Claude 可用；没配的 zcode、pi 是 not_configured。和主人看到的一致。"""
        self.requery()
        agents = self.listing(); by = {a['name']: a for a in agents}
        self.assertEqual({n: by[n]['status'] for n in by}, {'claude': 'ok', 'zcode': 'not_configured', 'agy': 'no_model', 'pi': 'not_configured', 'devin': 'no_model'})
        self.assertEqual((by['agy']['model'], by['devin']['model']), ('', ''))
        self.assert_same_as_owner_sees(agents)

    def test_list_ok_after_owner_picks_model(self):
        """主人用 /agents default 定了模型：agy、devin 可用，status ok，why 空，model 就是定下的那个。和主人看到的一致。"""
        self.ready()
        agents = self.listing(); by = {a['name']: a for a in agents}
        for n, m in (('agy', AGY_A), ('devin', FREE)):
            self.assertEqual((by[n]['usable'], by[n]['status'], by[n]['why'], by[n]['model']), (True, 'ok', '', m), by[n])
        self.assert_same_as_owner_sees(agents)

    def test_list_disabled(self):
        """配置里写 agy:false（主人关掉了）：disabled，不可用，就算主人之前定过模型。和主人看到的一致。"""
        self.cmd(f'/agents default agy {AGY_A}')
        self.set_agents({'agy': False}); self.requery()
        agents = self.listing(); by = {a['name']: a for a in agents}
        self.assertEqual((by['agy']['usable'], by['agy']['status']), (False, 'disabled'), by['agy'])
        self.assert_same_as_owner_sees(agents)

    def test_list_not_installed(self):
        """PATH 里没有 devin：not_installed。和主人看到的一致。"""
        (self.fdir / 'devin').unlink(); self.requery()
        agents = self.listing(); by = {a['name']: a for a in agents}
        self.assertEqual((by['devin']['usable'], by['devin']['status']), (False, 'not_installed'), by['devin'])
        self.assert_same_as_owner_sees(agents)

    def test_list_not_logged_in(self):
        """devin 装了没登录：not_logged_in。和主人看到的一致。"""
        self.not_logged_in(); self.requery()
        agents = self.listing(); by = {a['name']: a for a in agents}
        self.assertEqual((by['devin']['usable'], by['devin']['status']), (False, 'not_logged_in'), by['devin'])
        self.assert_same_as_owner_sees(agents)

    def test_list_unusable(self):
        """agy 装了但用不了（查清单时退出码非 0）：unusable，就算主人定过模型。和主人看到的一致。"""
        self.cmd(f'/agents default agy {AGY_A}')
        (self.fdir / 'agy.fail').write_text('error: quota exhausted zz-boom-7\n'); self.requery()
        agents = self.listing(); by = {a['name']: a for a in agents}
        self.assertEqual((by['agy']['usable'], by['agy']['status']), (False, 'unusable'), by['agy'])
        self.assert_same_as_owner_sees(agents)

    def test_list_config_error(self):
        """配置里把 agy 写成了字符串：config_error。和主人看到的一致。"""
        self.set_agents({'agy': 'x'}); self.requery()
        agents = self.listing(); by = {a['name']: a for a in agents}
        self.assertEqual((by['agy']['usable'], by['agy']['status']), (False, 'config_error'), by['agy'])
        self.assert_same_as_owner_sees(agents)

    def test_list_model_from_config_and_billing(self):
        """model 是当前生效的模型：配置里写了就是配置里的。billing：订阅制的 agy 是 subscription，按模型标价的 devin 是 per_model。"""
        self.set_agents({'agy': self.cfg('agy', AGY_B), 'devin': self.cfg('devin', FREE2)}); self.requery()
        by = self.by_name()
        self.assertEqual((by['agy']['status'], by['agy']['model'], by['agy']['billing']), ('ok', AGY_B, 'subscription'), by['agy'])
        self.assertEqual((by['devin']['status'], by['devin']['model'], by['devin']['billing']), ('ok', FREE2, 'per_model'), by['devin'])

    def test_list_in_repo_ignores_repos_list(self):
        """带 --repo：in_repo 恒为 true。配置里留着 repos 名单（哪怕写着别的仓库、空名单）也不参与判断：权限跟成员走，智能体不按仓库划。
        usable/status 不受 --repo 影响。不带 --repo 时 in_repo 也是 true。"""
        self.set_agents({'agy': self.cfg('agy', AGY_A, [str(self.e.repo)]), 'devin': self.cfg('devin', FREE, [self.other_repo()])}); self.requery()
        by = self.by_name('--repo', 'proj')
        self.assertEqual({n: by[n]['in_repo'] for n in ('claude', 'agy', 'devin')}, {'claude': True, 'agy': True, 'devin': True})
        self.assertNotIn('可用范围', json.dumps(by, ensure_ascii=False)); self.assertNotIn('试点', json.dumps(by, ensure_ascii=False))
        self.assertEqual((by['devin']['usable'], by['devin']['status']), (True, 'ok'), '不在这个项目的名单里，不改它本身能不能用')
        self.assertEqual({a['in_repo'] for a in self.listing()}, {True}, '不带 --repo 恒为 true')

    def test_list_in_repo_true_without_repos_config(self):
        """自动发现的（配置里没写 repos 名单）：带 --repo 时 in_repo 是 true。"""
        self.ready()
        by = self.by_name('--repo', 'proj')
        self.assertEqual({n: by[n]['in_repo'] for n in ('claude', 'agy', 'devin')}, {'claude': True, 'agy': True, 'devin': True})

    def test_list_reads_cache_only_even_when_cold(self):
        """从没查过清单（没有缓存）时调 list：照样给回执，不起智能体程序去查。"""
        self.assertEqual(self.rows(), [], '夹具自己不该先跑过假程序')
        self.listing(); self.listing('--repo', 'proj')
        self.assertEqual(self.rows(), [])

    def test_list_does_not_requery_after_catalog_changed(self):
        """清单查好以后外面的程序变了（多了个模型、掉了登录）：list 不重查，照缓存答，假程序没被执行。"""
        self.ready()
        before = self.by_name()
        (self.fdir / 'agy.models').write_text(AGY_MODELS + 'gemini-4-brand-new\tBrand New\n'); self.not_logged_in()
        n = len(self.rows())
        self.assertEqual(self.by_name(), before)
        self.assertEqual(len(self.rows()), n)

    def test_list_is_read_only(self):
        """list 只读：连调两次回执逐字相同，状态目录、任务目录、配置文件的内容不变。"""
        self.ready(); self.lead()
        s = self.snap()
        self.listing('--repo', 'proj'); a = self.raw
        self.listing('--repo', 'proj'); b = self.raw
        self.assertEqual(a, b)
        self.assertEqual(self.snap(), s)

    # ================= choose：选谁 =================
    def test_choose_prefer_when_usable(self):
        """prefer 能用：选它。fell_back 是 false，note 是空串，recommended 是 prefer，tried 只有它一家（status ok）；后备不去试。"""
        self.ready()
        d = self.choose('devin', 'agy,claude')
        self.assertIs(d['ok'], True, d)
        self.assertEqual((d['agent'], d['recommended'], d['fell_back'], d['note']), ('devin', 'devin', False, ''), d)
        self.assertEqual(self.tried(d), [('devin', 'ok')]); self.assertEqual(d['tried'][0]['why'], '')

    def test_choose_without_fallback(self):
        """不写 --fallback：prefer 能用就选它。"""
        self.ready()
        d = self.choose('agy')
        self.assertEqual((d['ok'], d['agent'], d['fell_back'], d['note']), (True, 'agy', False, ''), d)

    def test_choose_uses_current_model_and_effort(self):
        """没指定模型：回执的 model、effort 就是这家当前生效的（和 list 里的一样）。"""
        self.ready()
        by = self.by_name()
        for n, m in (('devin', FREE), ('agy', AGY_A)):
            d = self.choose(n)
            self.assertEqual((d['agent'], d['model'], d['effort']), (n, m, by[n]['effort']), d)

    def test_choose_falls_back_to_first_usable(self):
        """prefer 不能用：按 fallback 的顺序选第一家能用的。fell_back 是 true；note 是给人看的一句话，写了推荐谁、实际用谁；
        tried 按尝试顺序，含不行的那家（原因和 list 一致）和选中的那家，排在后面的不去试。"""
        self.cmd(f'/agents default agy {AGY_A}'); self.not_logged_in(); self.requery()
        by = self.by_name()
        d = self.choose('devin', 'agy,claude')
        self.assertEqual((d['ok'], d['agent'], d['recommended'], d['fell_back']), (True, 'agy', 'devin', True), d)
        self.assertEqual(d['model'], AGY_A, d)
        self.assertEqual(self.tried(d), [('devin', 'not_logged_in'), ('agy', 'ok')])
        self.assertEqual(d['tried'][0]['why'], by['devin']['why'])
        self.assertTrue(d['note'].strip(), d); self.assert_names(d['note'], 'devin', 'agy')

    def test_choose_tried_keeps_order_through_several_failures(self):
        """前面几家都不行：tried 按 prefer、fallback 的顺序逐家记下各自的 status（和 list 一致），最后是选中的那家。"""
        self.set_agents({'agy': False}); (self.fdir / 'devin').unlink(); self.requery()
        by = self.by_name()
        d = self.choose('pi', 'devin,agy,zcode,claude')
        self.assertEqual((d['ok'], d['agent'], d['recommended'], d['fell_back']), (True, 'claude', 'pi', True), d)
        self.assertEqual(self.tried(d), [('pi', 'not_configured'), ('devin', 'not_installed'), ('agy', 'disabled'), ('zcode', 'not_configured'), ('claude', 'ok')])
        for t in d['tried']: self.assertEqual(t['why'], by[t['name']]['why'], t)
        self.assert_names(d['note'], 'pi', 'claude')

    def test_choose_order_decides_not_registry_order(self):
        """几家都能用时，选谁只看 prefer、fallback 写的顺序。"""
        self.ready()
        self.assertEqual(self.choose('devin', 'claude,agy')['agent'], 'devin')
        self.assertEqual(self.choose('claude', 'agy,devin')['agent'], 'claude')
        self.set_agents({'agy': False}); self.requery()
        self.assertEqual(self.choose('agy', 'devin,claude')['agent'], 'devin')
        self.assertEqual(self.choose('agy', 'claude,devin')['agent'], 'claude')

    def test_choose_ignores_repos_list(self):
        """带 --repo：repos 名单写着别的仓库的那家照选，不退到下一家，tried 里只有它、状态是 ok；回执里没有“可用范围”“试点”。不带 --repo 时一样。"""
        self.set_agents({'agy': self.cfg('agy', AGY_A, [self.other_repo()]), 'devin': self.cfg('devin', FREE, [str(self.e.repo)])}); self.requery()
        d = self.choose('agy', 'devin,claude', '--repo', 'proj')
        self.assertEqual((d['ok'], d['agent'], d['fell_back']), (True, 'agy', False), d)
        self.assertEqual(self.tried(d), [('agy', 'ok')], d)
        self.assertNotIn('可用范围', json.dumps(d, ensure_ascii=False)); self.assertNotIn('试点', json.dumps(d, ensure_ascii=False))
        d = self.choose('agy', 'devin,claude')
        self.assertEqual((d['agent'], d['fell_back']), ('agy', False), d)

    def test_choose_all_unavailable(self):
        """候选全不能用：ok 是 false，tried 按顺序记下每一家，error 里每一家都提到；没有选中的智能体。"""
        self.not_logged_in(); self.set_agents({'agy': False}); self.requery()
        d = self.choose('devin', 'agy,zcode')
        self.assertIs(d['ok'], False, d)
        self.assertEqual(self.tried(d), [('devin', 'not_logged_in'), ('agy', 'disabled'), ('zcode', 'not_configured')])
        self.assert_names(d['error'], 'devin', 'agy', 'zcode')

    def test_choose_all_usable_with_lists_elsewhere(self):
        """候选都能用、repos 名单都写着别的仓库：带 --repo 照选第一家（权限跟成员走），不是 ok false。"""
        self.set_agents({'agy': self.cfg('agy', AGY_A, [self.other_repo()]), 'devin': self.cfg('devin', FREE, [self.other_repo()])}); self.requery()
        d = self.choose('agy', 'devin', '--repo', 'proj')
        self.assertIs(d['ok'], True, d)
        self.assertEqual((d['agent'], d['fell_back']), ('agy', False), d)
        self.assertEqual(self.tried(d), [('agy', 'ok')])

    # ================= choose：名字 =================
    def test_choose_accepts_alias_and_answers_formal_name(self):
        """名字接受别名（antigravity 就是 agy，glm 就是 zcode）；回执里的 agent、recommended、tried 一律是正式名字。"""
        self.ready()
        d = self.choose('antigravity', 'claude')
        self.assertEqual((d['ok'], d['agent'], d['recommended'], d['fell_back']), (True, 'agy', 'agy', False), d)
        self.assertEqual(self.tried(d), [('agy', 'ok')])
        d = self.choose('glm', 'antigravity')
        self.assertEqual((d['agent'], d['recommended'], d['fell_back']), ('agy', 'zcode', True), d)
        self.assertEqual(self.tried(d), [('zcode', 'not_configured'), ('agy', 'ok')])

    def test_choose_tries_duplicates_once(self):
        """同一家在 prefer 和 fallback 里重复出现（含用别名重复）只试一次。"""
        self.ready()
        d = self.choose('zcode', 'glm,zcode,pi,zcode,pi,claude,claude')
        self.assertEqual(self.tried(d), [('zcode', 'not_configured'), ('pi', 'not_configured'), ('claude', 'ok')])
        self.assertEqual(d['agent'], 'claude')
        d = self.choose('agy', 'antigravity,agy')
        self.assertEqual(self.tried(d), [('agy', 'ok')])

    def test_choose_duplicates_once_when_all_fail(self):
        """全不能用时重复的也只记一次。"""
        self.requery()
        d = self.choose('zcode', 'pi,zcode,glm,pi')
        self.assertIs(d['ok'], False, d)
        self.assertEqual(self.tried(d), [('zcode', 'not_configured'), ('pi', 'not_configured')])

    def test_choose_unknown_prefer(self):
        """prefer 是不认识的名字：ok false，error 指出是哪个名字；不往后选（后备里有能用的也不选）。"""
        self.ready()
        d = self.choose('nosuchagent', 'claude,agy')
        self.assertIs(d['ok'], False, d)
        self.assertIn('nosuchagent', d['error'], d)
        self.assertNotIn('ok', [t['status'] for t in d['tried']], '不继续往后选')

    def test_choose_unknown_in_fallback_stops_there(self):
        """prefer 不能用，轮到 fallback 里一个不认识的名字：ok false，error 指出这个名字；它后面那家能用的不选。"""
        self.ready()
        d = self.choose('zcode', 'nosuchagent,claude')
        self.assertIs(d['ok'], False, d)
        self.assertIn('nosuchagent', d['error'], d)
        self.assertNotIn('claude', [t['name'] for t in d['tried']], '不继续往后选')

    # ================= choose：--model / --effort =================
    def test_model_free_one_from_catalog_is_taken(self):
        """--model 给按模型标价的 devin 指定清单里的免费模型（不是主人定的默认）：接受，回执的 model 是它。"""
        self.ready()
        d = self.choose('devin', 'claude', '--model', f'devin={FREE2}')
        self.assertEqual((d['ok'], d['agent'], d['model'], d['fell_back']), (True, 'devin', FREE2, False), d)

    def test_model_subscription_catalog_one_is_taken(self):
        """--model 给订阅制的 agy 指定清单里的模型（不是默认）：接受。"""
        self.ready()
        d = self.choose('agy', 'claude', '--model', f'agy={AGY_B}')
        self.assertEqual((d['ok'], d['agent'], d['model'], d['fell_back']), (True, 'agy', AGY_B, False), d)

    def test_model_paid_not_allowed_falls_through(self):
        """--model 指定 devin 清单里的付费模型，主人没定过它：这一家记 model_not_allowed，继续试下一家。"""
        self.ready()
        d = self.choose('devin', 'agy,claude', '--model', f'devin={PAID}')
        self.assertEqual((d['ok'], d['agent'], d['fell_back']), (True, 'agy', True), d)
        self.assertEqual(self.tried(d), [('devin', 'model_not_allowed'), ('agy', 'ok')])
        self.assertTrue(d['tried'][0]['why'].strip(), d)
        self.assertEqual(d['model'], AGY_A, '没给 agy 指定模型，用它当前生效的')
        self.assert_names(d['note'], 'devin', 'agy')

    def test_model_paid_ok_when_owner_made_it_default(self):
        """--model 指定的付费模型正是主人用 /agents default 定下的默认模型：接受。"""
        self.ready(devin=PAID)
        d = self.choose('devin', 'claude', '--model', f'devin={PAID}')
        self.assertEqual((d['ok'], d['agent'], d['model'], d['fell_back']), (True, 'devin', PAID, False), d)

    def test_model_unknown_falls_through(self):
        """--model 指定的模型不在这家的清单里：这一家记 model_unknown，继续试下一家（订阅制的 agy 也一样）。"""
        self.ready()
        d = self.choose('devin', 'agy,claude', '--model', 'devin=not-a-model,agy=also-not-a-model')
        self.assertEqual((d['ok'], d['agent'], d['fell_back']), (True, 'claude', True), d)
        self.assertEqual(self.tried(d), [('devin', 'model_unknown'), ('agy', 'model_unknown'), ('claude', 'ok')])

    def test_model_per_agent_applies_to_the_right_one(self):
        """--model 写了几家：各用各的。devin 的不认识被跳过，选中 agy 时带的是给 agy 指定的模型。"""
        self.ready()
        d = self.choose('devin', 'agy', '--model', f'devin=not-a-model,agy={AGY_B}')
        self.assertEqual((d['ok'], d['agent'], d['model']), (True, 'agy', AGY_B), d)
        self.assertEqual(self.tried(d), [('devin', 'model_unknown'), ('agy', 'ok')])

    def test_model_rejections_can_make_all_fail(self):
        """指定的模型都不行、又没有别的后备：ok false，tried 里是 model_not_allowed / model_unknown，error 提到这两家。"""
        self.ready()
        d = self.choose('devin', 'agy', '--model', f'devin={PAID},agy=not-a-model')
        self.assertIs(d['ok'], False, d)
        self.assertEqual(self.tried(d), [('devin', 'model_not_allowed'), ('agy', 'model_unknown')])
        self.assert_names(d['error'], 'devin', 'agy')

    def test_effort_for_chosen_agent(self):
        """--effort 给某一家指定思考档：选中它时回执的 effort 是指定的；只写给别家的不影响选中的这家。"""
        self.ready()
        d = self.choose('devin', 'claude', '--model', f'devin={FREE2}', '--effort', 'devin=high')
        self.assertEqual((d['ok'], d['agent'], d['model'], d['effort']), (True, 'devin', FREE2, 'high'), d)
        base = self.choose('agy')
        d = self.choose('agy', 'devin', '--effort', 'devin=low')
        self.assertEqual((d['agent'], d['effort']), ('agy', base['effort']), d)

    def test_choose_with_model_does_not_change_default(self):
        """choose 带 --model 只是这一次的选法：主人定的默认模型没变（list 和主人看到的都还是原来那个）。"""
        self.ready()
        self.choose('devin', 'claude', '--model', f'devin={FREE2}')
        self.assertEqual(self.by_name()['devin']['model'], FREE)
        self.assertEqual(self.choose('devin')['model'], FREE)
        self.assertIn(f'模型 {FREE}', self.shown()[1]['devin'])

    # ================= choose：只读、不起程序 =================
    def test_choose_is_read_only_and_repeatable(self):
        """choose 只读：选中、退到后备、带 --model 被拒、全不可用、名字不认识，各连调两次回执逐字相同；状态目录、任务目录、配置文件的内容不变。"""
        self.cmd(f'/agents default agy {AGY_A}'); self.cmd(f'/agents default devin {FREE}'); self.requery(); self.lead()
        s = self.snap()
        for prefer, fb, extra in (('agy', 'claude', ()), ('zcode', 'devin,claude', ('--repo', 'proj')), ('devin', 'agy', ('--model', f'devin={PAID}', '--effort', 'agy=high')),
                                  ('zcode', 'pi', ()), ('nosuchagent', 'claude', ())):
            self.choose(prefer, fb, *extra); a = self.raw
            self.choose(prefer, fb, *extra); b = self.raw
            self.assertEqual(a, b, (prefer, fb, extra))
        self.assertEqual(self.snap(), s)

    def test_choose_reads_cache_only_even_when_cold(self):
        """从没查过清单时调 choose：照样给回执，不起智能体程序（假的命令行程序一次没被执行）。"""
        self.assertEqual(self.rows(), [], '夹具自己不该先跑过假程序')
        d = self.choose('agy', 'devin,claude')
        self.assertEqual((d['ok'], d['agent']), (True, 'claude'), '没定模型的两家不能用，退到 Claude：' + str(d))
        self.assertEqual(self.rows(), [])

    def test_choose_does_not_launch_after_seeding(self):
        """清单查好以后 choose（含带 --model 核对清单）不再执行假程序：calls.jsonl 一行没多。"""
        self.ready()
        n = len(self.rows()); self.assertGreater(n, 0, '主人查清单时假程序应当被执行过，这个标记才有意义')
        self.choose('devin', 'agy,claude'); self.choose('devin', 'agy', '--model', f'devin={PAID},agy={AGY_B}', '--repo', 'proj'); self.choose('zcode', 'pi')
        self.assertEqual(len(self.rows()), n)

    # ================= 谁能调 =================
    def test_chat_member_and_task_sessions_can_all_call(self):
        """主控聊天那一轮、成员（项目主负责人）的任务、不属于成员的任务都能调 list 和 choose，拿到的是一样的内容。"""
        self.ready()
        lists = [self.listing(who=w) for w in ('chat', 'lead', 'task')]
        self.assertEqual(lists[0], lists[1]); self.assertEqual(lists[1], lists[2])
        for w in ('chat', 'lead', 'task'):
            d = self.choose('zcode', 'devin,claude', who=w)
            self.assertEqual((d['ok'], d['agent'], d['fell_back']), (True, 'devin', True), (w, d))


if __name__ == '__main__':
    unittest.main()
