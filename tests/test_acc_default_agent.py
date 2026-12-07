"""缺省智能体和能力登记（“没装 Claude 也能用”的地基）的验收测试：tasks.py agents --do list 每一家多一个 caps（八项能力，布尔）；
tasks.py agents --do default 按 配置 tasks.default_agent → 主人 /agents use 定的 → agents_order 的顺序，选第一家可用、能用于该项目、具备该用途所需能力的；
主人用 /agents use 名字 / auto 定和清缺省智能体，/agents 标出当前缺省的是谁、来自哪里。查询只读、不起智能体程序。

Input:  test_ops_cmds.Harness 的临时实例；假的 claude、agy、devin、pi、zcode 是临时目录里的 Python 脚本，放在 PATH 最前面，每次被执行都在 calls.jsonl 记一行；
        场景靠改实例配置（tasks.agents、tasks.default_agent、tasks.agents_order）、改假程序的登录状态、主人的斜杠命令造出来；命令走真的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按接口约定写、只走公开入口（服务命令和斜杠命令），内容全是虚构的；不联网，不跑真的 agy、devin、claude。
        哪家有什么能力不写死：期望值从 list 回执里的 usable、in_repo、caps 推出来
"""
import json, os, shutil, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from test_acc_agent_discover import FAKE, AGY_MODELS, DEVIN_MODELS  # noqa: E402

CAPS = ('oneshot', 'structured_output', 'resume', 'compact', 'budget', 'cloud_control', 'terminal_handoff', 'quota', 'no_tools')
# 用途 → 需要的能力（约定原文）；None 是没有额外要求
NEED = {'ctrl_chat': (), 'member_chat': ('resume',), 'task_run': (), 'accept': ('structured_output', 'no_tools'), 'ambient': ('structured_output', 'no_tools'),
        'compact': ('compact',), 'retro': ('oneshot', 'no_tools'), 'decide': ('no_tools',), 'cloud_launch': ('cloud_control',), 'terminal_handoff': ('terminal_handoff',)}
ORDER = ('claude', 'agy', 'devin', 'pi', 'zcode')   # agents_order 不写时的顺序
FREE, AGY_A = 'swe-2-high', 'gemini-4-neon-high'
LIST_KEYS = {'name': str, 'label': str, 'usable': bool, 'status': str, 'why': str, 'model': str, 'effort': str, 'in_repo': bool}


def uniq(xs):
    out = []
    for x in xs:
        if x not in out: out.append(x)
    return out


def full_order(given=()):
    """agents_order 写了一部分：不认识的名字忽略，漏掉的几家按缺省顺序接在后面。"""
    head = uniq([n for n in given if n in ORDER])
    return head + [n for n in ORDER if n not in head]


class DefaultAgent(OC.Harness):
    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-defagent-')); self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for n in ('claude', 'agy', 'devin', 'pi', 'zcode'):
            p = self.fdir / n
            p.write_text(FAKE % {'py': sys.executable, 'dir': str(self.fdir)}); p.chmod(0o755)
        (self.fdir / 'agy.models').write_text(AGY_MODELS)
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        # PATH：假程序目录 + 夹具自己那份干净的 PATH。fdir 里的五家都是假程序；不带本机登录用户的 PATH，撞不上真 claude。
        new_path = f'{self.fdir}:{self.e.env["PATH"]}'
        old = os.environ['PATH']; os.environ['PATH'] = new_path; self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = new_path
        tmp = (tempfile.gettempdir(), str(self.e.inst), str(self.fdir))
        for n in ('claude', 'agy', 'devin', 'pi', 'zcode'):
            hit = shutil.which(n, path=new_path)
            self.assertTrue(hit and os.path.realpath(hit).startswith(tuple(os.path.realpath(x) for x in tmp)), f'夹具的 PATH 里 {n} 必须是假程序，现在是 {hit}')
        self.set_agents({})
        self._tok = self._plain = None

    # ---- 夹具：造场景 ----
    def set_tasks(self, **kv):
        """改这个临时实例配置的 tasks.<键>（磁盘上的 config.json 和进程内的配置同步改）；值是 None 就删掉这个键。"""
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8'))
        for k, v in kv.items():
            if v is None: cfg['tasks'].pop(k, None); self.t.T.pop(k, None)
            else: cfg['tasks'][k] = json.loads(json.dumps(v)); self.t.T[k] = json.loads(json.dumps(v))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
    def set_agents(self, agents): self.set_tasks(agents=agents)
    def cfg(self, name, model, repos=None):
        d = {'bin': str(self.fdir / name), 'model': model}
        if repos is not None: d['repos'] = repos
        return d
    def zcode_cfg(self): return {'cmd': [str(self.fdir / 'zcode')], 'model': 'glm-good', 'models': ['glm-good'], 'repos': [str(self.e.repo)]}
    def other_repo(self): return str(self.e.work / 'elsewhere')

    def fire(self, text, **kw):
        """从真的 IM 入口发一条斜杠命令（dispatch + drain），返回这条消息收到的回复；没回就是空串。"""
        ev = self.e.ev(text, **kw); n = len(self.e.sent)
        self.b.dispatch(ev); self.e.drain()
        return '\n'.join(c for a, mid, c in self.e.sent[n:] if a == 'reply' and mid == ev['message_id'])
    def cmd(self, text, **kw):
        """主人在私聊发的斜杠命令；服务当场回一句话，不起模型的一轮。"""
        n = len(self.e.streams)
        out = self.fire(text, **kw)
        self.assertTrue(out.strip(), f'{text}：服务应当当场回一句话')
        self.assertEqual(self.e.streams[n:], [], f'{text}：斜杠命令不该起模型')
        return out
    def requery(self): self.cmd('/agents refresh')
    def ready(self, zcode=True):
        """agy、devin 能用（主人用 /agents default 定了模型）；zcode 也配上，多一家可用的。"""
        self.assertIn(AGY_A, self.cmd(f'/agents default agy {AGY_A}'))
        self.assertIn(FREE, self.cmd(f'/agents default devin {FREE}'))
        if zcode: self.set_agents({'zcode': self.zcode_cfg()})
        self.requery()
    def not_logged_in(self): (self.fdir / 'devin.auth').write_text('Not logged in. Run devin auth login\n'); self.requery()
    def remove_claude(self):
        """PATH 里没有 claude（fdir 那份和夹具 bin 里的备底都拿掉）：造“没装 Claude”。"""
        for p in (self.fdir / 'claude', self.e.bin / 'claude'): p.unlink(missing_ok=True)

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
    def grant(self, who, args):
        if who == 'chat':
            self._tok = self._tok or self.b.box_open('p2p:oc_p', None)
            self.b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': self._tok})
            self.b.box_expect(self._tok, OC.bash('python3 tasks.py ' + ' '.join(args)))
        elif who == 'task':
            self._plain = self._plain or self.e.task()
            self.b.grant(os.getpid(), {'task': self._plain['id']})
        else:
            self.b.grant(os.getpid(), {'task': self.lead()['id']})
    def ask(self, args, who='lead'):
        """谁（lead 项目主负责人这个成员的任务、task 不属于成员的任务、chat 主控聊天那一轮）跑 python3 tasks.py agents --do …（真子进程）。
        返回回执（dict），原文留在 self.raw。回执必须是标准输出里的一行 JSON；这条命令期间假程序一次都不许被执行。"""
        args = ['agents', '--do', *args]
        self.grant(who, args)
        before = self.rows()
        try: r = self.run_cmd(args)
        finally: self.b.ungrant(os.getpid())
        self.raw = r.stdout
        said = f'tasks.py {" ".join(args)} 的输出：{r.stdout!r} {r.stderr[-600:]!r}'
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        if len(lines) != 1: self.fail('回执应当是标准输出里的一行 JSON。' + said)
        try: d = json.loads(lines[0])
        except ValueError: self.fail('回执不是 JSON。' + said)
        if not isinstance(d, dict) or not isinstance(d.get('ok'), bool): self.fail('回执应当是带 ok（true/false）的对象。' + said)
        self.assertEqual(self.rows()[len(before):], [], '这条命令不许起智能体程序：假的命令行程序被执行了')
        return d

    def listing(self, repo=None, who='lead'):
        d = self.ask(['list'] + (['--repo', repo] if repo else []), who)
        self.assertIs(d['ok'], True, d); self.assertIsInstance(d.get('agents'), list, d)
        for a in d['agents']:
            for k, typ in LIST_KEYS.items():
                self.assertIn(k, a, a); self.assertIsInstance(a[k], typ, f'{k}：{a}')
            self.assertIn('caps', a, f'list 的每一家都要有 caps：{a}')
            self.assertIsInstance(a['caps'], dict, a)
            self.assertEqual(sorted(a['caps']), sorted(CAPS), f'caps 的字段要齐、不多不少：{a}')
            for k in CAPS: self.assertIsInstance(a['caps'][k], bool, f'caps.{k} 要是布尔：{a}')
        by = {a['name']: a for a in d['agents']}
        for n in ORDER: self.assertIn(n, by, d)
        return by

    def default(self, purpose=None, repo=None, who='lead', known=True):
        """tasks.py agents --do default。known=False 是“不认识的用途”那种，约定只说 ok:false，不核对别的字段。"""
        args = ['default'] + (['--purpose', purpose] if purpose is not None else []) + (['--repo', repo] if repo else [])
        d = self.ask(args, who)
        if not known: return d
        self.assertEqual(d.get('purpose'), purpose or 'task_run', d)
        self.assertIsInstance(d.get('skipped'), list, f'成功、失败的回执都带 skipped：{d}')
        for s in d['skipped']:
            self.assertIsInstance(s, dict, d)
            for k in ('name', 'status', 'why'): self.assertIsInstance(s.get(k), str, f'skipped 每一项都有 name、status、why：{d}')
            self.assertTrue(s['status'].strip() and s['why'].strip(), f'被跳过的要写状态和原因：{d}')
            self.assertNotEqual(s['status'], 'ok', d)
        if d['ok']:
            for k in ('agent', 'model', 'effort', 'source', 'why'): self.assertIsInstance(d.get(k), str, f'{k}：{d}')
            self.assertIn(d['source'], ('config', 'owner', 'order'), d)
            self.assertIsInstance(d.get('degraded'), bool, d)
            self.assertEqual(bool(d['why'].strip()), d['degraded'], f'degraded 时 why 是一句话，否则是空串：{d}')
            self.assertNotIn(d['agent'], [s['name'] for s in d['skipped']], f'选中的那家不在 skipped 里：{d}')
        else:
            self.assertIsInstance(d.get('error'), str, d); self.assertTrue(d['error'].strip(), d)
            self.assertFalse(d.get('agent'), '失败的回执里不该有选中的智能体：' + str(d))
        return d
    def ok(self, purpose=None, repo=None, who='lead'):
        d = self.default(purpose, repo, who)
        self.assertIs(d['ok'], True, d)
        return d

    def use(self, name):
        """主人发 /agents use 名字，并核对真的存下了：查询回执选中它、来源是主人定的。"""
        out = self.cmd(f'/agents use {name}')
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['degraded']), (name, 'owner', False), f'/agents use {name} 回的是：{out}；之后查到：{d}')
        return out
    def who_now(self):
        d = self.ok()
        return d['agent'], d['source']

    def mentions(self, text, by, *names):
        """这句给人看的话里提到了这几家（正式名字或显示名都算）。"""
        for n in names:
            self.assertTrue(n.lower() in text.lower() or by[n]['label'].lower() in text.lower(), f'这句话里应当提到 {n}：{text}')

    # ---- 期望值：照约定的三步顺序，用 list 回执推 ----
    @staticmethod
    def why_not(a, need):
        out = []
        if not a['usable']: out.append(a['status'])
        if not a['in_repo']: out.append('not_in_repo')
        if any(not a['caps'][cap] for cap in need): out.append('no_capability')
        return out
    def expect(self, by, purpose='task_run', cfg=None, owner=None, order=()):
        """返回 {ok, agent, source, degraded, skipped:[(名字, [可能的 status…])…]}。同一家只试一次；几种原因同时成立时约定没说记哪个，都算对。
        degraded 是 None：配置和主人各定了一家、选中的是配置那家，约定没说主人那家没选上算不算，不核对。"""
        need = NEED[purpose]
        seq = [(s, n) for s, n in (('config', cfg), ('owner', owner)) if n] + [('order', n) for n in full_order(order)]
        skipped, seen = [], set()
        for src, n in seq:
            if n in seen: continue
            seen.add(n)
            bad = self.why_not(by[n], need)
            if bad: skipped.append((n, bad)); continue
            named = uniq([x for x in (cfg, owner) if x])
            degraded = False if all(x == n for x in named) else True if n not in named or src == 'owner' else None
            return {'ok': True, 'agent': n, 'source': src, 'degraded': degraded, 'skipped': skipped}
        return {'ok': False, 'skipped': skipped}
    def check(self, d, exp, by, note=''):
        note = f'{note}\n回执：{d}\n期望：{exp}'
        self.assertIs(d['ok'], exp['ok'], note)
        self.assertEqual(uniq([s['name'] for s in d['skipped']]), [n for n, _ in exp['skipped']], 'skipped 按尝试顺序，正好是选中那家之前试过的几家。' + note)
        allowed = dict(exp['skipped'])
        for s in d['skipped']: self.assertIn(s['status'], allowed[s['name']], note)
        if d['ok']:
            self.assertEqual((d['agent'], d['source']), (exp['agent'], exp['source']), note)
            self.assertEqual((d['model'], d['effort']), (by[d['agent']]['model'], by[d['agent']]['effort']), '模型和思考档是这家当前生效的（和 list 一样）。' + note)
            if exp['degraded'] is not None: self.assertIs(d['degraded'], exp['degraded'], note)
        else:
            self.mentions(d['error'], by, *[n for n, _ in exp['skipped']])
            for x in d['skipped']:
                self.assertTrue(x['why'] in d['error'] or x['status'] in d['error'],
                                f"error 要写清 {x['name']} 为什么不行：{d['error']}；skipped 里是 {x}")

    # ================= 能力登记 =================
    def test_caps_on_every_agent_all_bool(self):
        """list 的每一家（含没配、不能用的）都有 caps：八个字段齐全、不多不少，值都是布尔；带不带 --repo、谁来调都一样。"""
        self.requery()
        a = self.listing(); b = self.listing('proj'); c = self.listing(who='chat'); d = self.listing(who='task')
        self.assertFalse(a['zcode']['usable'] or a['pi']['usable'], '这个场景里要有不能用的几家')
        for other in (b, c, d): self.assertEqual({n: other[n]['caps'] for n in other}, {n: a[n]['caps'] for n in a})

    def test_caps_are_declared_not_tied_to_availability(self):
        """caps 是各家适配器声明的：这一家没选模型、能用、被关掉、没装，caps 都是同一份。"""
        self.requery(); first = {n: a['caps'] for n, a in self.listing().items()}
        self.ready(zcode=False); by = self.listing()
        self.assertEqual((by['agy']['status'], by['devin']['status']), ('ok', 'ok'), by)
        self.assertEqual({n: a['caps'] for n, a in by.items()}, first)
        self.set_agents({'agy': False}); (self.fdir / 'devin').unlink(); self.requery(); by = self.listing()
        self.assertEqual((by['agy']['status'], by['devin']['status']), ('disabled', 'not_installed'), by)
        self.assertEqual({n: a['caps'] for n, a in by.items()}, first)

    # ================= 解析顺序 =================
    def test_nothing_set_picks_first_usable_in_order(self):
        """配置没写、主人没定：选 agents_order 里第一家满足的。source 是 order，degraded 是 false，why 是空串，model、effort 是这家当前生效的。"""
        self.ready(); by = self.listing()
        d = self.ok()
        self.check(d, self.expect(by), by)
        self.assertEqual((d['source'], d['degraded'], d['why']), ('order', False, ''), d)
        self.assertEqual(d['agent'], next(n for n in ORDER if by[n]['usable']), d)

    def test_purpose_defaults_to_task_run(self):
        """不写 --purpose 就是 task_run：回执的 purpose 是 task_run，内容和明写 task_run 一样；写了别的用途，回执里就是那个用途。"""
        self.ready()
        a = self.ok(); b = self.ok('task_run')
        self.assertEqual(a['purpose'], 'task_run'); self.assertEqual(a, b)
        self.assertEqual(self.ok('ctrl_chat')['purpose'], 'ctrl_chat')

    def test_owner_choice_beats_order(self):
        """主人 /agents use 定了一家（不是顺序里的第一家）：选它，source 是 owner，不算降级，skipped 是空的。"""
        self.ready(); by = self.listing()
        self.assertNotEqual(self.who_now(), ('devin', 'owner'))
        self.use('devin')
        d = self.ok()
        self.check(d, self.expect(by, owner='devin'), by)
        self.assertEqual((d['agent'], d['source'], d['degraded'], d['why'], d['skipped'], d['model']), ('devin', 'owner', False, '', [], FREE), d)

    def test_config_beats_owner_choice(self):
        """主人先定了 agy，后来配置里写了 tasks.default_agent=devin：配置在前，选 devin，source 是 config，skipped 是空的。"""
        self.ready(); by = self.listing()
        self.use('agy')
        self.set_tasks(default_agent='devin')
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['skipped'], d['model']), ('devin', 'config', [], FREE), d)
        self.check(d, self.expect(by, cfg='devin', owner='agy'), by)

    def test_config_alone_beats_order(self):
        """只有配置写了 tasks.default_agent：选它，source 是 config，不算降级。"""
        self.ready(); by = self.listing()
        self.set_tasks(default_agent='agy')
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['degraded'], d['why'], d['skipped'], d['model']), ('agy', 'config', False, '', [], AGY_A), d)
        self.check(d, self.expect(by, cfg='agy'), by)

    def test_config_choice_unusable_falls_to_owner_choice(self):
        """配置定的那家不可用：落到主人定的那家。source 是 owner；配置定的没被选中，degraded 是 true，why 一句话提到它；skipped 里记着它和它在 list 里的状态。"""
        self.ready(); self.use('agy')
        self.set_tasks(default_agent='devin'); self.not_logged_in(); by = self.listing()
        self.assertEqual(by['devin']['status'], 'not_logged_in', by['devin'])
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('agy', 'owner', True), d)
        self.assertEqual([(s['name'], s['status']) for s in d['skipped']], [('devin', 'not_logged_in')], d)
        self.mentions(d['why'], by, 'devin')
        self.check(d, self.expect(by, cfg='devin', owner='agy'), by)

    def test_config_choice_unusable_falls_to_order(self):
        """配置定的那家不可用、主人没定：按顺序找。source 是 order，degraded 是 true，why 提到配置定的那家。"""
        self.ready(); self.set_tasks(default_agent='devin'); self.not_logged_in(); by = self.listing()
        d = self.ok()
        self.assertEqual((d['source'], d['degraded']), ('order', True), d)
        self.assertEqual(d['skipped'][0]['name'], 'devin', d); self.assertEqual(d['skipped'][0]['status'], 'not_logged_in', d)
        self.mentions(d['why'], by, 'devin')
        self.check(d, self.expect(by, cfg='devin'), by)

    def test_owner_choice_unusable_falls_to_order_and_says_so(self):
        """主人定的那家后来不可用了：继续按顺序找，并在回执里说明——degraded 是 true，why 一句话提到主人定的那家，skipped 第一项是它（状态和 list 一致）。"""
        self.ready(); self.use('devin')
        self.not_logged_in(); by = self.listing()
        d = self.ok()
        self.assertEqual((d['source'], d['degraded']), ('order', True), d)
        self.assertNotEqual(d['agent'], 'devin')
        self.assertEqual((d['skipped'][0]['name'], d['skipped'][0]['status']), ('devin', by['devin']['status']), d)
        self.mentions(d['why'], by, 'devin')
        self.check(d, self.expect(by, owner='devin'), by)

    def test_owner_choice_comes_back_when_usable_again(self):
        """主人定的那家不可用时没被清掉：它恢复可用后又选回它，不降级。"""
        self.ready(); self.use('devin')
        self.not_logged_in()
        self.assertNotEqual(self.ok()['agent'], 'devin')
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n'); self.requery()
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('devin', 'owner', False), d)

    # ================= skipped 的顺序和 status =================
    def test_skipped_lists_each_failure_in_order_with_list_status(self):
        """前面几家都不行：skipped 按尝试顺序逐家记下 list 里的 status（没配、没装、关掉），选中的那家不在里面；没人指定，所以不算降级。"""
        self.set_tasks(agents_order=['pi', 'devin', 'agy', 'zcode', 'claude'])
        self.set_agents({'agy': False}); (self.fdir / 'devin').unlink(); self.requery()
        by = self.listing()
        self.assertEqual([by[n]['status'] for n in ('pi', 'devin', 'agy', 'zcode', 'claude')], ['not_configured', 'not_installed', 'disabled', 'not_configured', 'ok'], by)
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['degraded'], d['why']), ('claude', 'order', False, ''), d)
        self.assertEqual([(s['name'], s['status']) for s in d['skipped']], [('pi', 'not_configured'), ('devin', 'not_installed'), ('agy', 'disabled'), ('zcode', 'not_configured')], d)

    def test_agents_after_the_chosen_one_are_not_tried(self):
        """选中以后不再往后试：skipped 里没有排在选中那家后面的。"""
        self.set_tasks(agents_order=['devin', 'agy', 'claude', 'pi', 'zcode'])
        self.ready(zcode=False); self.not_logged_in()
        d = self.ok()
        self.assertEqual(d['agent'], 'agy', d)
        self.assertEqual([(s['name'], s['status']) for s in d['skipped']], [('devin', 'not_logged_in')], d)

    # ================= in_repo =================
    def test_repo_skips_agent_not_in_that_project(self):
        """带 --repo：可用但不在这个项目名单里的那家跳过（status 是 not_in_repo），落到下一家；不带 --repo 时照选它。"""
        self.set_tasks(agents_order=['agy', 'devin', 'claude'])
        self.set_agents({'agy': self.cfg('agy', AGY_A, [self.other_repo()]), 'devin': self.cfg('devin', FREE, [str(self.e.repo)])}); self.requery()
        by = self.listing('proj')
        self.assertEqual((by['agy']['usable'], by['agy']['in_repo'], by['devin']['in_repo']), (True, False, True), by)
        d = self.ok(repo='proj')
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('devin', 'order', False), d)
        self.assertEqual([(s['name'], s['status']) for s in d['skipped']], [('agy', 'not_in_repo')], d)
        d = self.ok()
        self.assertEqual((d['agent'], d['skipped']), ('agy', []), d)

    def test_repo_applies_to_owner_and_config_choice_too(self):
        """主人定的、配置定的那家也要能用于该项目：不在名单里就落到下一步，算降级，why 提到它；不带 --repo 时照选它。"""
        self.set_agents({'agy': self.cfg('agy', AGY_A, [self.other_repo()]), 'devin': self.cfg('devin', FREE, [str(self.e.repo)])}); self.requery()
        by = self.listing('proj')
        self.use('agy')
        d = self.ok(repo='proj')
        self.assertEqual((d['degraded'], d['skipped'][0]['name'], d['skipped'][0]['status']), (True, 'agy', 'not_in_repo'), d)
        self.mentions(d['why'], by, 'agy')
        self.check(d, self.expect(by, owner='agy'), by)
        self.cmd('/agents use auto'); self.set_tasks(default_agent='agy')
        d = self.ok(repo='proj')
        self.assertEqual((d['source'], d['degraded'], d['skipped'][0]['name'], d['skipped'][0]['status']), ('order', True, 'agy', 'not_in_repo'), d)
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('agy', 'config', False), d)

    # ================= 每种用途的能力要求 =================
    def test_every_purpose_requires_its_capability(self):
        """九种用途各自的能力要求：轮流把每一家排在 agents_order 第一位，每种用途选中的都是顺序里第一家“可用且 caps 里有该用途所需能力”的；
        缺能力的那家记在 skipped 里，status 是 no_capability。期望从 list 的 caps 推，不写死哪家有什么能力。"""
        self.ready(); by = self.listing()
        usable = [n for n in ORDER if by[n]['usable']]
        self.assertGreaterEqual(len(usable), 4, by)
        for first in usable:
            order = [first] + [n for n in ORDER if n != first]
            self.set_tasks(agents_order=order)
            for purpose, need in NEED.items():
                d = self.default(purpose)
                exp = self.expect(by, purpose, order=order)
                self.check(d, exp, by, f'{first} 排第一，用途 {purpose}')
                if d['ok']:
                    for cap in need: self.assertIs(by[d['agent']]['caps'][cap], True, f'{purpose} 需要 {cap}：{d}')
                for s in d['skipped']:
                    if by[s['name']]['usable']:
                        self.assertEqual(s['status'], 'no_capability', f'可用的那家被跳过只能是缺能力：{d}')
                        self.assertTrue(any(not by[s['name']]['caps'][cap] for cap in need), d)

    def test_purposes_without_requirement_take_anyone_usable(self):
        """ctrl_chat、task_run 没有额外的能力要求：谁可用且排第一就是谁。"""
        self.ready(); by = self.listing()
        for first in [n for n in ORDER if by[n]['usable']]:
            self.set_tasks(agents_order=[first])
            for purpose in ('ctrl_chat', 'task_run'):
                d = self.ok(purpose)
                self.assertEqual((d['agent'], d['skipped'], d['source']), (first, [], 'order'), d)

    def test_named_choice_lacking_capability_is_passed_over(self):
        """主人定的、配置定的那家可用、但不具备这个用途要的能力：这个用途落到按顺序找，degraded 是 true，why 提到它，skipped 第一项是它（no_capability）；
        没有能力要求的用途照旧选它。用 list 的 caps 临时挑得出这种场景的哪家，不写死。"""
        self.ready(); by = self.listing()
        pairs = [(n, p) for n in ORDER if by[n]['usable'] for p, need in NEED.items() if need and any(not by[n]['caps'][cap] for cap in need)]
        self.assertTrue(pairs, f'几家可用的智能体里至少有一家缺某个用途要的能力，这条才造得出来：{ {n: by[n]["caps"] for n in by} }')
        done = set()
        for n, p in pairs:
            if n in done: continue
            done.add(n)
            for source in ('owner', 'config'):
                self.set_tasks(default_agent=None); self.cmd('/agents use auto')
                if source == 'owner': self.use(n)
                else: self.set_tasks(default_agent=n)
                kw = {'owner': n} if source == 'owner' else {'cfg': n}
                d = self.default(p)
                self.check(d, self.expect(by, p, **kw), by, f'{source} 定了 {n}，用途 {p}')
                self.assertEqual((d['skipped'][0]['name'], d['skipped'][0]['status']), (n, 'no_capability'), d)
                if d['ok']:
                    self.assertEqual((d['source'], d['degraded']), ('order', True), d); self.mentions(d['why'], by, n)
                d = self.ok('task_run')
                self.assertEqual((d['agent'], d['source'], d['degraded']), (n, source, False), d)
        self.set_tasks(default_agent=None); self.cmd('/agents use auto')

    # ================= 全不可用、不认识的用途 =================
    def test_nobody_satisfies(self):
        """四家关掉、Claude 没装以后，逐个用途核对：有一家满足就选它；没有任何一家满足就是 ok:false，带 purpose、skipped（按尝试顺序的每一家），
        error 里每一家都提到，没有选中的智能体。"""
        self.ready()
        self.assertIs(self.default('task_run')['ok'], True, '对照：有可用的时候是 ok:true')
        self.set_tasks(agents={'agy': False, 'devin': False, 'zcode': False, 'pi': False}); self.remove_claude(); self.requery()
        by = self.listing()
        self.assertEqual([n for n in ORDER if by[n]['usable']], [], '这个场景要求五家都不可用：' + str(by))
        for purpose in NEED:
            d = self.default(purpose)
            exp = self.expect(by, purpose)
            self.check(d, exp, by, purpose)
            if not d['ok']:
                self.assertEqual(uniq([s['name'] for s in d['skipped']]), list(ORDER), d)
                for k in ('agent', 'model', 'source'): self.assertFalse(d.get(k), d)

    def test_nobody_satisfies_with_owner_choice(self):
        """主人定的那家和别的几家都不满足时，回执和上一条一样照实给：主人定的那家排在 skipped 最前面。"""
        self.ready(); self.use('devin')
        self.set_tasks(agents={'agy': False, 'devin': False, 'zcode': False, 'pi': False}); self.remove_claude(); self.requery()
        by = self.listing()
        self.assertEqual([n for n in ORDER if by[n]['usable']], [], '这个场景要求五家都不可用：' + str(by))
        for purpose in NEED:
            d = self.default(purpose)
            self.check(d, self.expect(by, purpose, owner='devin'), by, purpose)
            self.assertEqual((d['skipped'][0]['name'], d['skipped'][0]['status']), ('devin', 'disabled'), d)
            if d['ok']: self.assertEqual((d['source'], d['degraded']), ('order', True), d)

    def test_unknown_purpose(self):
        """不认识的用途：ok 是 false，说得出原因，不选任何一家；认识的九种用途都不会这样报。"""
        self.ready(); by = self.listing()
        for purpose in NEED:
            d = self.default(purpose)
            self.assertEqual(d['ok'], self.expect(by, purpose)['ok'], d)
        for bad in ('nosuchpurpose', 'task'):
            d = self.default(bad, known=False)
            self.assertIs(d['ok'], False, d)
            self.assertIsInstance(d.get('error'), str, d); self.assertTrue(d['error'].strip(), d)
            self.assertFalse(d.get('agent'), d)

    # ================= agents_order =================
    def test_order_unset_is_claude_agy_devin_pi_zcode(self):
        """agents_order 不写：顺序是 claude、agy、devin、pi、zcode。每种用途选中的都是这个顺序里第一家满足的，前面不满足的按这个顺序记在 skipped 里。"""
        self.ready(); by = self.listing()
        for purpose in NEED:
            d = self.default(purpose)
            self.check(d, self.expect(by, purpose), by, purpose)
        self.assertEqual(self.ok()['agent'], 'claude')

    def test_order_written_decides(self):
        """agents_order 写了：按写的顺序。几家都可用时，谁排第一选谁。"""
        self.ready()
        for order, want in ((['devin', 'agy', 'claude', 'pi', 'zcode'], 'devin'), (['agy', 'claude', 'devin', 'zcode', 'pi'], 'agy'), (['zcode', 'devin', 'agy', 'pi', 'claude'], 'zcode')):
            self.set_tasks(agents_order=order)
            d = self.ok()
            self.assertEqual((d['agent'], d['source'], d['skipped']), (want, 'order', []), (order, d))

    def test_order_partial_is_completed_in_default_order(self):
        """agents_order 只写了几家：漏掉的按缺省顺序接在后面。写的两家都不行时，落到缺省顺序里的第一家；每种用途都对得上补全后的顺序。"""
        self.ready(zcode=False); self.not_logged_in(); by = self.listing()
        self.set_tasks(agents_order=['zcode', 'devin'])
        d = self.ok()
        self.assertEqual(d['agent'], 'claude', d)
        self.assertEqual([(s['name'], s['status']) for s in d['skipped']], [('zcode', 'not_configured'), ('devin', 'not_logged_in')], d)
        for given in (['zcode', 'devin'], ['pi'], ['devin', 'pi', 'agy']):
            self.set_tasks(agents_order=given)
            for purpose in NEED:
                self.check(self.default(purpose), self.expect(by, purpose, order=given), by, f'{given} {purpose}')
        self.set_tasks(agents_order=['agy'])
        self.assertEqual(self.ok()['agent'], 'agy')

    def test_order_unknown_name_is_ignored_and_reported(self):
        """agents_order 里有不认识的名字：/status 里报这个配置错；解析时忽略它，其余照旧（它后面那家照选，skipped 里没有它）。"""
        self.ready()
        self.set_tasks(agents_order=['devin', 'agy'])
        self.assertEqual(self.ok()['agent'], 'devin')
        self.assertNotIn('nosuchagent', self.cmd('/status'))
        self.set_tasks(agents_order=['nosuchagent', 'devin', 'agy'])
        d = self.ok()
        self.assertEqual((d['agent'], d['source'], d['skipped']), ('devin', 'order', []), d)
        st = self.cmd('/status')
        self.assertIn('nosuchagent', st, st); self.assertIn('agents_order', st, st)
        self.not_logged_in()
        d = self.ok()
        self.assertEqual(d['agent'], 'agy', d)
        self.assertEqual([s['name'] for s in d['skipped']], ['devin'], d)

    # ================= /agents use =================
    def test_use_saves_to_state_not_config(self):
        """/agents use 名字：存下来（之后的查询选它，来源是主人定的），回的话里提到这一家；配置文件一个字节不变，存的是状态。"""
        self.ready(); by = self.listing()
        cfg = (self.e.inst / 'config.json').read_bytes(); before = self.snap()
        out = self.use('devin')
        self.mentions(out, by, 'devin')
        self.assertEqual((self.e.inst / 'config.json').read_bytes(), cfg)
        self.assertNotIn('default_agent', json.loads((self.e.inst / 'config.json').read_text(encoding='utf-8'))['tasks'])
        self.assertNotEqual({k: v for k, v in self.snap().items() if '/state/' in k}, {k: v for k, v in before.items() if '/state/' in k}, '应当存进了状态目录')
        self.assertEqual(self.e.streams, [], '服务当场回，不起模型')
        self.use('agy')   # 再定一次就换成新的
        self.assertEqual(self.ok(who='chat')['agent'], 'agy'); self.assertEqual(self.ok(who='task')['agent'], 'agy')

    def test_use_auto_clears(self):
        """/agents use auto：清掉主人定的，回到按顺序第一家可用；没定过时发 auto 也不出错。"""
        self.ready()
        base = self.who_now()
        self.assertEqual(base[1], 'order')
        self.use('devin')
        self.cmd('/agents use auto')
        d = self.ok()
        self.assertEqual(((d['agent'], d['source']), d['degraded'], d['skipped']), (base, False, []), d)
        self.cmd('/agents use auto')
        self.assertEqual(self.who_now(), base)

    def test_use_unknown_name_is_refused(self):
        """/agents use 不认识的名字：拒绝，不保存——原来定的还在；没定过的也不会因此变成定了。"""
        self.ready()
        self.use('agy')
        out = self.cmd('/agents use nosuchagent')
        self.assertIn('nosuchagent', out, '拒绝要指出是哪个名字：' + out)
        self.assertEqual(self.who_now(), ('agy', 'owner'), out)
        self.cmd('/agents use auto'); base = self.who_now()
        self.cmd('/agents use nosuchagent')
        d = self.ok()
        self.assertEqual(((d['agent'], d['source']), d['degraded']), (base, False), d)

    def test_use_unusable_agent_is_refused_with_reason(self):
        """/agents use 一家当前不可用的（没登录、没配、关掉）：拒绝并说原因（提到这一家），不保存，原来定的还在；它能用了以后再发就存得下。"""
        self.ready(zcode=False); self.use('agy')
        self.not_logged_in(); by = self.listing()
        self.assertEqual((by['devin']['status'], by['zcode']['status']), ('not_logged_in', 'not_configured'), by)
        ok_reply = self.cmd('/agents use agy')
        for n in ('devin', 'zcode'):
            out = self.cmd(f'/agents use {n}')
            self.mentions(out, by, n)
            self.assertTrue(by[n]['why'] in out or by[n]['status'] in out or any(w in out for w in ('不可用', '不能用', '没装', '没配', '没登录', '关掉')), '拒绝要说出为什么不可用：' + out)
            self.assertNotEqual(out, ok_reply.replace('agy', n))
            self.assertEqual(self.who_now(), ('agy', 'owner'), out)
        self.use('claude')
        self.set_agents({'agy': False}); self.requery()
        out = self.cmd('/agents use agy')
        self.mentions(out, by, 'agy')
        self.assertTrue(any(w in out for w in ('不可用', '不能用', '关掉', 'disabled')), '关掉以后拒绝要说出原因：' + out)
        self.assertEqual(self.who_now(), ('claude', 'owner'), out)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n'); self.requery()
        self.use('devin')

    def test_use_is_refused_when_config_names_default(self):
        """配置里写了 tasks.default_agent：/agents use（含 auto）被拒，提示去改配置，什么都不存、什么都不清；
        把配置那一项拿掉以后，主人原先定的还在。"""
        self.ready()
        self.use('devin')
        self.set_tasks(default_agent='agy')
        for text in ('/agents use zcode', '/agents use auto'):
            out = self.cmd(text)
            self.assertTrue('配置' in out or 'default_agent' in out or 'config' in out.lower(), f'{text} 应当提示去改配置：' + out)
            self.assertEqual(self.who_now(), ('agy', 'config'), out)
        self.set_tasks(default_agent=None)
        self.assertEqual(self.who_now(), ('devin', 'owner'), '被拒的那两次不该存下来、也不该清掉原先定的')

    def test_use_only_counts_from_owner_in_person(self):
        """只有主人本人发的斜杠命令算数：同事在私聊、在群里发 /agents use 名字、/agents use auto，缺省智能体都不变。"""
        self.ready(); self.use('agy')
        for text in ('/agents use devin', '/agents use auto'):
            for kw in ({'chat': 'oc_m', 'chat_type': 'p2p'}, {'chat': 'oc_g', 'chat_type': 'group'}):
                out = self.fire(text, sender=A.MATE, **kw)
                self.assertEqual(self.who_now(), ('agy', 'owner'), f'同事发 {text}（{kw}）不该生效，服务回的是：{out!r}')

    def test_use_written_in_controller_reply_does_not_count(self):
        """主人让主控代办：主控在回复里写“/agents use devin”也不算主人亲自发的斜杠命令，主人定的还是原来那家。"""
        self.ready(); self.use('agy')
        self.turns([('/agents use devin', [])])
        self.say('帮我把缺省智能体换成 devin')
        self.assertEqual(self.who_now(), ('agy', 'owner'))

    # ================= /agents 的显示 =================
    def test_agents_shows_current_default_and_where_from(self):
        """/agents 标出当前缺省的是哪一家、来自哪里：按顺序、主人定的、配置三种来源下的显示各不相同，都提到查询回执里选中的那一家；
        主人换一家，显示跟着换。"""
        self.ready(zcode=False); by = self.listing()
        shown = {}
        d = self.ok(); self.assertEqual(d['source'], 'order'); shown['order'] = self.cmd('/agents'); self.mentions(shown['order'], by, d['agent'])
        self.use('devin'); shown['owner'] = self.cmd('/agents'); self.mentions(shown['owner'], by, 'devin')
        self.use('agy'); shown['owner2'] = self.cmd('/agents'); self.mentions(shown['owner2'], by, 'agy')
        self.cmd('/agents use auto'); self.set_tasks(default_agent='devin')
        d = self.ok(); self.assertEqual((d['agent'], d['source']), ('devin', 'config'), d)
        shown['config'] = self.cmd('/agents'); self.mentions(shown['config'], by, 'devin')
        self.assertEqual(len(set(shown.values())), 4, f'四种情形的显示应当各不相同：{shown}')
        for key, words in (('order', ('顺序', '第一家', '自动', 'order')), ('owner', ('主人', 'use', 'owner')), ('config', ('配置', 'default_agent', 'config'))):
            self.assertTrue(any(w.lower() in shown[key].lower() for w in words), f'{key} 来源没有在显示里标明：{shown[key]}')
        self.assertEqual(self.e.streams, [], '服务当场回，不起模型')

    # ================= 只读、不起程序 =================
    def test_default_is_read_only_and_repeatable(self):
        """default 只读：选中、降级、带 --repo、各种用途、不认识的用途，各连调两次回执逐字相同；状态目录、任务目录、配置文件的内容不变；
        假的命令行程序一次没被执行（ask 里逐条核对）。"""
        self.ready(); self.use('devin'); self.not_logged_in(); self.lead()
        self._plain = self.e.task(); self._tok = self.b.box_open('p2p:oc_p', None)
        n = len(self.rows()); self.assertGreater(n, 0, '主人查清单时假程序应当被执行过，这个标记才有意义')
        s = self.snap()
        self.assertIs(self.ok()['degraded'], True, '对照：这个场景是主人定的那家不可用')
        for who in ('lead', 'task', 'chat'):
            for purpose, repo in ((None, None), ('accept', 'proj'), ('cloud_launch', None)):
                self.default(purpose, repo, who); a = self.raw
                self.default(purpose, repo, who); b = self.raw
                self.assertEqual(a, b, (who, purpose, repo))
            self.default('nosuchpurpose', who=who, known=False); a = self.raw
            self.default('nosuchpurpose', who=who, known=False); b = self.raw
            self.assertEqual(a, b)
        self.assertEqual(self.snap(), s, '查询不许改状态、任务目录和配置')
        self.assertEqual(len(self.rows()), n)

    def test_default_reads_cache_only_even_when_cold(self):
        """从没查过清单（没有缓存）时调 default：照样给回执（没定模型的两家不可用，选的是按顺序第一家可用的），不起智能体程序去查。"""
        self.assertEqual(self.rows(), [], '夹具自己不该先跑过假程序')
        self.lead(); before = self.snap()
        d = self.ok(); d2 = self.ok('accept', 'proj')
        self.assertEqual(self.rows(), [])
        by = self.listing(); self.assertEqual(self.rows(), [])
        self.assertEqual(self.snap(), before, '冷缓存查询也不许改状态、任务目录和配置')
        self.check(d, self.expect(by), by)
        self.assertEqual(d['source'], 'order', d); self.assertNotIn(d['agent'], ('agy', 'devin'), d); self.assertNotIn(d2['agent'], ('agy', 'devin'), d2)

    def test_default_does_not_requery_after_outside_changes(self):
        """清单查好以后外面的程序变了（掉了登录，但没重查）：default 照缓存答，不重查，假程序没被执行。"""
        self.ready(); self.use('devin')
        (self.fdir / 'devin.auth').write_text('Not logged in. Run devin auth login\n')
        n = len(self.rows())
        d = self.ok()
        self.assertEqual((d['agent'], d['source']), ('devin', 'owner'), d)
        self.assertEqual(len(self.rows()), n)

    # ================= 谁能调 =================
    def test_chat_member_and_task_sessions_can_all_call(self):
        """主控聊天那一轮、成员（项目主负责人）的任务、不属于成员的任务都能调 default，拿到的内容一样。"""
        self.ready(); self.use('devin')
        for purpose, repo in ((None, None), ('member_chat', 'proj'), ('cloud_launch', None)):
            got = {w: self.default(purpose, repo, w) for w in ('chat', 'lead', 'task')}
            self.assertEqual(got['chat'], got['lead'], (purpose, repo)); self.assertEqual(got['lead'], got['task'], (purpose, repo))
        for w in ('chat', 'lead', 'task'):
            d = self.ok(who=w)
            self.assertEqual((d['agent'], d['source']), ('devin', 'owner'), (w, d))


if __name__ == '__main__':
    unittest.main()
