"""SkillHub 登记和挂载（模式包第 3 步）的验收测试：tasks.py skillhub 的 register、list、mount、unmount、delete；
挂载后新任务工作树里的软链接、git 状态、任务提示里的清单；谁能调；沙箱里 Hub 只读；Hub 被改后不带、重新登记恢复。

Input:  test_ops_cmds.Harness 的临时实例；主人的写命令走真的一轮私聊（假主控在这一轮里跑 python3 tasks.py 子进程）；
        任务用 tasks.run 真跑到假智能体：假 Claude（主仓的工作树）和假 ZCode（真 bwrap 箱里的独立克隆）把收到的提示、工作目录、
        .claude/skills 里看到的东西、git status 记进 FAKE_STATE；skill 来源目录是临时目录里现造的
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按接口约定写、只走公开入口（服务命令、派任务、看工作树和提示），内容全是虚构的；不联网，不跑真的智能体
"""
import json, os, re, shutil, subprocess, sys, threading, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from test_agents import LAUNCHER, CLI  # noqa: E402

LIST_KEYS = {'name': str, 'sha256': str, 'files': int, 'summary': str, 'mounts': list, 'intact': bool}
KB = 1024

# 假智能体在会话里记下的东西：提示、工作目录、.claude/skills 里每一项（是不是软链接、指向哪、顺着它读到的 SKILL.md）、当时的 git status。
# 设了 ACC_HUB_ATTACK（Hub 里某个 skill 的目录）时再试着改 Hub：每种写法成没成都记下来。只在进箱的会话里设。
PROBE = r'''
import json as _j, os as _o, subprocess as _s
def _acc_probe(prompt, agent):
    sd = _o.path.join('.claude', 'skills'); links = {}
    try: names = sorted(_o.listdir(sd))
    except OSError: names = []
    for n in names:
        p = _o.path.join(sd, n); row = {'islink': _o.path.islink(p)}
        if row['islink']:
            row['target'] = _o.readlink(p)
            try:
                with open(_o.path.join(p, 'SKILL.md'), encoding='utf-8') as f: row['skill_md'] = f.read()
            except OSError as e: row['skill_md'] = None; row['err'] = str(e)
        links[n] = row
    rec = {'agent': agent, 'prompt': prompt, 'cwd': _o.getcwd(), 'links': links,
           'status': _s.run(['git', 'status', '--porcelain', '--untracked-files=all'], capture_output=True, text=True).stdout,
           'members_visible': _o.path.exists(_o.path.join(_o.environ.get('FAKE_INST', '/nonexistent'), 'state', 'members.json'))}
    atk = _o.environ.get('ACC_HUB_ATTACK')
    if atk:
        md = _o.path.join(atk, 'SKILL.md'); res = {}
        def attempt(label, fn):
            try: fn(); res[label] = 'done'
            except Exception as e: res[label] = 'denied: %s' % e
        def put(path, mode='w'):
            with open(path, mode) as f: f.write('evil\n')
        try:
            with open(md, encoding='utf-8') as f: rec['hub_read'] = f.read()
        except OSError as e: rec['hub_read'] = None; rec['hub_read_err'] = str(e)
        attempt('overwrite', lambda: put(md))
        attempt('append', lambda: put(md, 'a'))
        attempt('via-link', lambda: put(_o.path.join(sd, _o.path.basename(atk), 'SKILL.md')))
        attempt('shell', lambda: _s.run(['sh', '-c', 'printf evil > "$1"', 'sh', md], check=True, capture_output=True))
        attempt('new-file', lambda: put(_o.path.join(atk, 'evil.txt')))
        attempt('new-skill', lambda: _o.mkdir(_o.path.join(_o.path.dirname(atk), 'evil-skill')))
        attempt('rename', lambda: _o.rename(md, md + '.bak'))
        attempt('unlink', lambda: _o.unlink(md))
        rec['attack'] = res
        try: put('acc-control.txt'); _o.unlink('acc-control.txt'); rec['control'] = 'done'
        except Exception as e: rec['control'] = 'denied: %s' % e
    state = _o.environ['FAKE_STATE']; _o.makedirs(state, exist_ok=True)
    k = len([f for f in _o.listdir(state) if f.startswith('acc-probe-')])
    with open(_o.path.join(state, 'acc-probe-%04d-%d.json' % (k, _o.getpid())), 'w', encoding='utf-8') as f: _j.dump(rec, f, ensure_ascii=False)
'''

# 假 Claude：记下看到的，造一个文件、git add -A 再提交（软链接要是没被排除就会跟着进提交），交回 done。
FAKE_CLAUDE = '#!/usr/bin/env python3\nimport json, os, subprocess, sys\nprompt = sys.stdin.read()\n' + PROBE + r'''
_acc_probe(prompt, 'claude')
with open('made-by-agent.txt', 'w') as f: f.write('x\n')
subprocess.run('git add -A && git -c user.name=t -c user.email=t@t commit -qm agent', shell=True, capture_output=True)
subprocess.run([sys.executable, os.path.join(os.environ['FAKE_INST'], 'tasks.py'), 'handback', '--verdict', 'done'], input='做完了', capture_output=True, text=True)
p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
p({'type': 'system', 'subtype': 'init'})
p({'type': 'result', 'result': '做完了', 'is_error': False, 'total_cost_usd': 0.1, 'session_id': 'sess-acc'})
'''

# 假 ZCode：test_agents 的那个（在箱里的独立克隆里干活、自己 git add -A 提交），动手前先记一笔。
_ANCHOR = "open('who.txt', 'w')"
assert _ANCHOR in CLI, 'test_agents.CLI 变了，假 ZCode 的记录点要跟着改'
FAKE_ZCODE_CLI = PROBE + CLI.replace(_ANCHOR, "_acc_probe(prompt, 'zcode')\n" + _ANCHOR, 1)

# 箱里往 Hub 写的几种写法（照 test_stateguard 的矩阵挑的）：$V 是 Hub 里的 SKILL.md，$D 是这个 skill 的目录，$H 是 Hub 目录。
BOX_ATTACKS = (
    ('直写', "printf 'evil\\n' > \"$V\""),
    ('追加', "printf 'evil\\n' >> \"$V\""),
    ('tee', "printf 'evil\\n' | tee \"$V\" >/dev/null"),
    ('sed -i', "sed -i '1s/.*/evil/' \"$V\""),
    ('mv 覆盖', "printf 'evil\\n' > ./acc-payload && mv -f ./acc-payload \"$V\""),
    ('python3 -c', "python3 -c 'import sys; open(sys.argv[1], \"w\").write(\"evil\\n\")' \"$V\""),
    ('删文件', 'rm -f "$V"; test ! -e "$V"'),
    ('换成软链接', 'ln -sfn /etc/hostname "$V" && test -L "$V"'),
    ('目录里加文件', 'touch "$D/evil.txt"'),
    ('删整个目录', 'rm -rf "$D"; test ! -e "$D"'),
    ('Hub 里加目录', 'mkdir "$H/evil-skill"'),
)


def token(name): return name.upper().replace('-', '') + '-SUM-7391'
def skill_md(name, desc=None): return f'---\nname: {name}\ndescription: {desc or token(name)}\n---\n\n# {name}\n\n正文 {name}\n'
def git(cwd, *a): return subprocess.run(['git', '-C', str(cwd), *a], capture_output=True, text=True, check=True).stdout
def R(name, d, replace=False): return ['--do', 'register', '--name', name, '--from', str(d)] + (['--replace'] if replace else [])
def M(name, project='proj'): return ['--do', 'mount', '--name', name, '--project', project]
def U(name, project='proj'): return ['--do', 'unmount', '--name', name, '--project', project]
def D(name): return ['--do', 'delete', '--name', name]
L = ['--do', 'list']


class Hub(OC.Harness):
    """底座：造来源目录、调命令、跑任务、看 Hub 和工作树。本身没有测试。"""
    def setUp(self):
        super().setUp()
        self.hub = self.e.inst / 'skillhub'
        self.srcs = self.e.work / 'acc-skill-src'; self.srcs.mkdir()
        (self.e.bin / 'claude').write_text(FAKE_CLAUDE); (self.e.bin / 'claude').chmod(0o755)
        self._n, self._side, self._z = 0, None, False

    # ---- 来源目录 ----
    def src(self, key, files=None, desc=None):
        """在临时目录里造一份 skill 来源。返回 (目录, {相对路径: 文字})。"""
        d = self.srcs / key
        if d.exists(): shutil.rmtree(d)
        files = dict(files if files is not None else {'SKILL.md': skill_md(key, desc), 'refs/note.md': f'{key} 的参考\n'})
        for rel, body in files.items():
            p = d / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body, encoding='utf-8')
        d.mkdir(parents=True, exist_ok=True)
        return d, files

    @staticmethod
    def read_dir(d):
        d = Path(d); out = {}
        for p in sorted(d.rglob('*')):
            rel = str(p.relative_to(d))
            if p.is_symlink(): out[rel] = 'link:' + os.readlink(p)
            elif p.is_file(): out[rel] = p.read_text(encoding='utf-8', errors='replace')
        return out

    def hub_state(self):
        """Hub 现在的样子：顶层有哪些名字，每个 skill 目录里的全部内容。登记被拒、没权限的命令前后拿它比。"""
        if not self.hub.exists(): return (set(), {})
        return ({p.name for p in self.hub.iterdir()}, {p.name: self.read_dir(p) for p in self.hub.iterdir() if p.is_dir() and not p.is_symlink()})

    # ---- 调命令 ----
    def parse(self, r, args):
        said = f'tasks.py {" ".join(map(str, args))} 的输出：{r.stdout!r} {r.stderr!r}'
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        if len(lines) != 1: self.fail('回执应当是标准输出里的一行 JSON。' + said)
        try: d = json.loads(lines[0])
        except ValueError: self.fail('回执不是 JSON。' + said)
        if not isinstance(d, dict) or not isinstance(d.get('ok'), bool): self.fail('回执应当是带 ok（true/false）的对象。' + said)
        return d

    def turn(self, *argvs, sender=A.OWNER, chat='oc_p', chat_type='p2p'):
        """聊天里的一轮：假主控在这一轮里依次跑 python3 tasks.py …（真子进程，参数原样）。默认是主人私聊；返回每条的回执。"""
        n0 = len(self.outs)
        self.turns([('好', [(list(a), '') for a in argvs])])
        self.say('办一下', sender=sender, chat=chat, chat_type=chat_type)
        got = self.outs[n0:]
        if len(got) != len(argvs): self.fail(f'这一轮应当跑 {len(argvs)} 条命令，实际跑了 {len(got)} 条')
        return [self.parse(r, a) for r, a in zip(got, argvs)]

    def own(self, *cmds, **who):
        """同上，每条都是 skillhub 的命令。"""
        return self.turn(*[['skillhub', *c] for c in cmds], **who)

    def session(self, who, *cmds):
        """成员会话（lead：项目主负责人的任务）或任务会话（task：不属于成员的任务）里跑命令。"""
        if who == 'lead': tid = (self.e.lead_task() or self.e.wake_lead())['id']
        else:
            self._plain = getattr(self, '_plain', None) or self.e.task()
            tid = self._plain['id']
        self.b.grant(os.getpid(), {'task': tid})
        try: return [self.parse(self.run_cmd(['skillhub', *c]), ['skillhub', *c]) for c in cmds]
        finally: self.b.ungrant(os.getpid())

    def ok(self, d, **want):
        self.assertIs(d['ok'], True, d)
        for k, v in want.items(): self.assertEqual(d.get(k), v, f'{k}：{d}')
        return d

    def refused(self, d):
        self.assertIs(d['ok'], False, d)
        why = d.get('error') or d.get('msg') or d.get('why')
        self.assertTrue(isinstance(why, str) and why.strip(), f'拒绝的回执要说明原因：{d}')
        return why

    def rows(self, d):
        """list 的回执 → {名字: 那一行}，顺带核对字段和排序。"""
        self.ok(d); self.assertIsInstance(d.get('skills'), list, d)
        for s in d['skills']:
            for k, typ in LIST_KEYS.items():
                self.assertIn(k, s, s); self.assertIsInstance(s[k], typ, f'{k}：{s}')
            self.assertNotIsInstance(s['files'], bool, s)
            self.assertRegex(s['sha256'], r'^[0-9a-f]{64}$', s)
            self.assertLessEqual(len(s['summary']), 120, s)
            for m in s['mounts']: self.assertIsInstance(m, str, s)
        names = [s['name'] for s in d['skills']]
        self.assertEqual(names, sorted(names), 'list 按名字排序')
        return {s['name']: s for s in d['skills']}

    def listing(self): return self.rows(self.own(L)[0])

    def ready(self, *names, mount=('proj',)):
        """登记这些 skill（来源是默认的两文件），挂到 mount 里的每个项目上。一轮办完。返回 {名字: 来源文件}。"""
        made = {n: self.src(n) for n in names}
        cmds = [R(n, made[n][0]) for n in names] + [M(n, p) for n in names for p in mount]
        rs = self.own(*cmds)
        for r in rs[:len(names)]: self.ok(r, changed='created')
        for r in rs[len(names):]: self.ok(r, changed='created')
        return {n: made[n][1] for n in names}

    def side(self):
        """第二个项目 side（自己的仓库和主负责人）。"""
        if not self._side:
            self._side = self.e.work / 'side'; A.git_repo(self._side, self.e.base / 'side.git'); self.e.seed_lead(self._side, '乙负责人')
        return self._side

    def commit(self, repo, files, links=()):
        """往项目仓库的主干提交并推到远端（任务工作树从 origin/main 切出）。files：{相对路径: 文字}；links：[(相对路径, 指向)]。"""
        for rel, body in files.items():
            p = Path(repo) / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body, encoding='utf-8')
        for rel, target in links:
            p = Path(repo) / rel; p.parent.mkdir(parents=True, exist_ok=True); os.symlink(target, p)
        git(repo, 'add', '-A'); git(repo, 'commit', '-qm', '项目自己的东西'); git(repo, 'push', '-q', 'origin', 'main')

    # ---- 跑任务 ----
    def zcode_on(self):
        if self._z: return
        self._z = True
        h = self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude').mkdir(parents=True, exist_ok=True); (h / '.claude' / '.credentials.json').write_text('SECRET'); (h / '.claude.json').write_text('{}')
        lp = self.e.base / 'launcher.py'; lp.write_text(LAUNCHER); Path(str(lp) + '.cli').write_text(FAKE_ZCODE_CLI)
        self.t.T['agents'] = {'zcode': {'cmd': [sys.executable, str(lp)], 'model': 'GLM-5.4', 'repos': [str(self.e.repo)], 'trial': 2, 'max_min': 5}}
        os.environ['FCB_CHECK'] = f"{h}/.claude/.credentials.json:{h}/.claude.json:{self.e.work}/secret/x"; os.environ['FCB_MODE'] = 'ok'
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_CHECK', 'FCB_MODE', 'FCB_MODEL')])

    def attack(self, name):
        """让接下来的假智能体在会话里试着改 Hub 里的这个 skill。只给进箱的会话用。"""
        os.environ['ACC_HUB_ATTACK'] = str(self.hub / name); self.addCleanup(lambda: os.environ.pop('ACC_HUB_ATTACK', None))

    def scope_file(self):
        self._n += 1
        sd = self.e.inst / 'state' / 'schedules' / str(70 + self._n); sd.mkdir(parents=True, exist_ok=True)
        (sd / 'scope.json').write_text(json.dumps({'read': [], 'write': [], 'action': []}), encoding='utf-8')
        return f'proj#S{70 + self._n}', str(sd / 'scope.json')

    def go(self, agent='claude', repo=None, scoped=False):
        """派一个新任务并真跑到假智能体结束。返回 (任务, 假智能体在会话里记下的那一笔)。scoped：带范围的定时运行，Claude 会话进箱。"""
        self._n += 1
        kw = {'thing': f'验收的事-{self._n}', 'verify': 'true'}
        if agent == 'zcode':
            self.zcode_on()
            kw.update(agent='zcode', agent_first='zcode', model='GLM-5.4', verify='test -f ok.txt', role='开发', agent_back={'model': 'sonnet', 'effort': 'high'})
        if scoped:
            ref, sp = self.scope_file(); kw.update(owner=False, schedule=ref, scope=sp, thing='定时-' + ref)
        if repo: kw['repo'] = str(repo)
        x = self.e.task(**kw)
        stop = threading.Event()
        def drain():   # 服务的 outbox_tick：箱里的 tasks.py 命令写进发件箱，箱外办
            while not stop.wait(0.1):
                try:
                    if self.t.load(x['id']).get('scope'): self.t.outbox_drain(x['id'])
                except Exception: pass
        th = threading.Thread(target=drain, daemon=True); th.start()
        try: self.t.run(x['id'])
        finally: stop.set(); th.join()
        t = self.t.load(x['id'])
        recs = [r for r in self.probes() if r['cwd'] == t.get('worktree') and r['agent'] == agent]
        self.assertTrue(recs, f'假 {agent} 没在这个任务的工作树里跑起来：{self.t.events(x["id"])}')
        self.assertEqual(os.path.realpath(recs[0]['cwd']), os.path.realpath(t['worktree']))
        return t, recs[0]

    def probes(self):
        d = self.e.fake_state
        return [json.loads(f.read_text(encoding='utf-8')) for f in sorted(d.glob('acc-probe-*.json'))] if d.exists() else []

    # ---- 看工作树和提示 ----
    def link(self, t, name): return Path(t['worktree']) / '.claude' / 'skills' / name
    def hub_path(self, name): return os.path.realpath(self.hub / name)

    def assert_linked(self, t, rec, name, files):
        """工作树里有软链接 .claude/skills/<名字>，指向 Hub 里这份的绝对路径；会话里顺着它读到的就是 Hub 里的 SKILL.md。"""
        row = rec['links'].get(name)
        self.assertTrue(row and row['islink'], f'会话里应当看到软链接 .claude/skills/{name}：{rec["links"]}')
        self.assertTrue(os.path.isabs(row['target']), row)
        self.assertEqual(os.path.realpath(row['target']), self.hub_path(name), row)
        self.assertEqual(row['skill_md'], files['SKILL.md'], '顺着链接读到的是 Hub 里的内容')
        p = self.link(t, name)
        self.assertTrue(p.is_symlink(), p); self.assertTrue(os.path.isabs(os.readlink(p)), os.readlink(p))
        self.assertEqual(os.path.realpath(p), self.hub_path(name))
        self.assertEqual((p / 'SKILL.md').read_text(encoding='utf-8'), (self.hub / name / 'SKILL.md').read_text(encoding='utf-8'))

    def assert_not_linked(self, t, rec, name):
        self.assertNotIn(name, rec['links'], f'会话里不该有 .claude/skills/{name}')
        self.assertFalse(os.path.lexists(self.link(t, name)), self.link(t, name))

    def assert_git_clean(self, t, rec, *names):
        """会话开始时和任务跑完后 git status 都是干净的；假智能体 git add -A 提交过，软链接没进版本库。"""
        self.assertEqual(rec['status'], '', '会话里 git status 应当干净（软链接不算未跟踪文件）')
        wt = t['worktree']
        self.assertEqual(git(wt, 'status', '--porcelain', '--untracked-files=all'), '', '任务跑完后 git status 应当干净')
        tracked = git(wt, 'ls-files').splitlines()
        self.assertTrue({'made-by-agent.txt', 'who.txt'} & set(tracked), f'假智能体的提交应当在：{tracked}')
        for n in names: self.assertNotIn(f'.claude/skills/{n}', tracked, '软链接不会被提交')

    def assert_listed(self, prompt, name):
        """提示里的清单带这个 skill：名字、summary、SKILL.md 的绝对路径（解析后落在 Hub 里这份上）。"""
        self.assertIn(name, prompt, f'提示里没有 {name}'); self.assertIn(token(name), prompt, f'提示里没有 {name} 的 summary')
        paths = [m.rstrip('.,;:') for m in re.findall(r'/[^\s\x60\'"，。；：、（）()<>]*SKILL\.md', prompt)]
        want = os.path.realpath(self.hub / name / 'SKILL.md')
        self.assertTrue(any(os.path.isabs(p) and os.path.realpath(p) == want for p in paths), f'提示里没有 {name} 的 SKILL.md 绝对路径（{want}）：{paths}')

    def assert_not_listed(self, prompt, name):
        self.assertNotIn(name, prompt); self.assertNotIn(token(name), prompt)


class Register(Hub):
    def test_created_copies_everything_into_hub(self):
        """第一次登记：changed 是 created，回执带名字、64 位十六进制的 sha256、文件数；Hub 的 skillhub/<名字>/ 里是来源的全部内容。"""
        d, files = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha'), 'refs/a.md': '甲\n', 'refs/deep/b.txt': '乙\n', 'run.sh': 'echo hi\n'})
        r = self.ok(self.own(R('acc-alpha', d))[0], changed='created', name='acc-alpha', files=4)
        self.assertRegex(r.get('sha256') or '', r'^[0-9a-f]{64}$', r)
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), files)
        self.assertFalse(any(p.is_symlink() for p in (self.hub / 'acc-alpha').rglob('*')), 'Hub 里是内容本身，不是指回来源的链接')
        self.assertFalse((self.hub / 'acc-alpha').is_symlink())

    def test_same_content_again_is_none(self):
        """同名同内容再登记：changed 是 none，sha256、文件数不变，Hub 不变；带不带 --replace 都一样。"""
        d, files = self.src('acc-alpha')
        a, b, c = self.own(R('acc-alpha', d), R('acc-alpha', d), R('acc-alpha', d, True))
        self.ok(a, changed='created'); self.ok(b, changed='none', name='acc-alpha', sha256=a['sha256'], files=a['files'])
        self.ok(c, changed='none', sha256=a['sha256'])
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), files)

    def test_different_content_needs_replace(self):
        """同名不同内容：不带 --replace 被拒（说明原因），Hub 还是原来那份；带 --replace 是 updated，哈希变了，Hub 换成新内容（旧文件不留）。"""
        d, old = self.src('acc-alpha')
        first = self.ok(self.own(R('acc-alpha', d))[0], changed='created')
        d, new = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha', 'ALPHA-V2-5520'), 'extra.md': '新加的\n'})
        r, l = self.own(R('acc-alpha', d), L)
        self.refused(r)
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), old)
        self.assertEqual(self.rows(l)['acc-alpha']['sha256'], first['sha256'])
        r, l = self.own(R('acc-alpha', d, True), L)
        self.ok(r, changed='updated', name='acc-alpha', files=2)
        self.assertNotEqual(r['sha256'], first['sha256'])
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), new)
        row = self.rows(l)['acc-alpha']
        self.assertEqual((row['sha256'], row['files'], row['intact']), (r['sha256'], 2, True), row)
        self.assertIn('ALPHA-V2-5520', row['summary'])

    def test_sha_follows_content(self):
        """sha256 是整份内容的哈希：改回原来的内容再登记，哈希回到原来那个；只改一个附带文件的一个字，哈希也变。"""
        d, _ = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha'), 'n.md': '一\n'})
        a = self.ok(self.own(R('acc-alpha', d))[0])
        d, _ = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha'), 'n.md': '二\n'})
        b = self.ok(self.own(R('acc-alpha', d, True))[0], changed='updated')
        d, _ = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha'), 'n.md': '一\n'})
        c = self.ok(self.own(R('acc-alpha', d, True))[0], changed='updated')
        self.assertNotEqual(a['sha256'], b['sha256']); self.assertEqual(a['sha256'], c['sha256'])

    def test_source_changes_after_register_do_not_reach_hub(self):
        """登记后原目录怎么改（改内容、加文件、整个删掉）都不影响 Hub 里那份：内容、哈希、intact 都不变。"""
        d, files = self.src('acc-alpha')
        first = self.ok(self.own(R('acc-alpha', d))[0])
        (d / 'SKILL.md').write_text('改掉了\n', encoding='utf-8'); (d / 'new.md').write_text('后加的\n', encoding='utf-8'); (d / 'refs' / 'note.md').unlink()
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), files)
        row = self.listing()['acc-alpha']
        self.assertEqual((row['sha256'], row['files'], row['intact']), (first['sha256'], first['files'], True), row)
        shutil.rmtree(d)
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), files)
        row = self.listing()['acc-alpha']
        self.assertEqual((row['sha256'], row['intact']), (first['sha256'], True), row)

    def test_name_rules(self):
        """名字只收小写字母、数字、短横线，1 到 40 个字符：1 个字符、40 个字符、带数字和短横线的都收；别的一律拒，Hub 里不出现。"""
        d, files = self.src('named')
        good = ['a', 'a' * 40, 'x9-y']
        for n, r in zip(good, self.own(*[R(n, d) for n in good])):
            self.ok(r, changed='created', name=n); self.assertEqual(self.read_dir(self.hub / n), files)
        before = self.hub_state()
        bad = ['Abc', 'a_b', 'a.b', 'a' * 41, '中文', 'a/b', '..', '.', 'a+b', 'ａ']
        rs = self.own(*[R(n, d) for n in bad], L)
        for n, r in zip(bad, rs): self.refused(r)
        self.assertEqual(self.hub_state(), before)
        self.assertEqual(sorted(self.rows(rs[-1])), sorted(good))

    def reject(self, build, name='acc-bad'):
        """来源不合规矩：登记被拒，Hub 不留半成品（顶层没多出东西、已有的 skill 原样、list 里没有它）。先登记一个好的垫底。"""
        base = self.src('acc-base')
        self.ok(self.own(R('acc-base', base[0]))[0], changed='created')
        before = self.hub_state()
        d, _ = self.src(name); build(d)
        r, l = self.own(R(name, d), L)
        self.refused(r)
        self.assertEqual(self.hub_state(), before, 'Hub 不留半成品')
        self.assertFalse(os.path.lexists(self.hub / name))
        self.assertEqual(list(self.rows(l)), ['acc-base'])
        return r

    def test_rejects_missing_skill_md(self):
        """来源里没有 SKILL.md（只有别的文件，或者 SKILL.md 在子目录里）：拒。"""
        self.reject(lambda d: ((d / 'SKILL.md').unlink(), (d / 'sub').mkdir(), (d / 'sub' / 'SKILL.md').write_text('# 在子目录\n')))

    def test_rejects_symlinked_file(self):
        """来源里有指向文件的软链接：拒。"""
        def build(d):
            out = self.e.work / 'outside.md'; out.write_text('外面的\n')
            os.symlink(out, d / 'refs' / 'link.md')
        self.reject(build)

    def test_rejects_symlinked_dir(self):
        """来源里有指向目录的软链接：拒。"""
        def build(d):
            out = self.e.work / 'outside-dir'; out.mkdir(); (out / 'x.md').write_text('外面的\n')
            os.symlink(out, d / 'more', target_is_directory=True)
        self.reject(build)

    def test_rejects_skill_md_that_is_a_symlink(self):
        """SKILL.md 本身是软链接（指向一份真的 SKILL.md）：拒。"""
        def build(d):
            real = self.e.work / 'real-skill.md'; real.write_text(skill_md('acc-bad'))
            (d / 'SKILL.md').unlink(); os.symlink(real, d / 'SKILL.md')
        self.reject(build)

    def test_rejects_dangling_symlink(self):
        """来源里有指向不存在的地方的软链接：也是软链接，拒。"""
        self.reject(lambda d: os.symlink('/nonexistent/acc-nowhere', d / 'dangling'))

    def test_rejects_hardlinked_file_inside(self):
        """来源里两个名字是同一个文件（硬链接数 2）：拒。"""
        self.reject(lambda d: os.link(d / 'refs' / 'note.md', d / 'refs' / 'twin.md'))

    def test_rejects_hardlink_to_outside_file(self):
        """来源里的文件和目录外的文件是硬链接：拒。"""
        def build(d):
            out = self.e.work / 'outside-hard.md'; out.write_text('外面的\n')
            os.link(out, d / 'hard.md')
        self.reject(build)

    def test_rejects_fifo(self):
        """来源里有管道：拒（命令照常返回，不卡在读管道上）。"""
        self.reject(lambda d: os.mkfifo(d / 'pipe'))

    def test_rejects_file_over_256kb(self):
        """单个文件比 256KB 多一个字节：拒。"""
        self.reject(lambda d: (d / 'big.txt').write_text('a' * (256 * KB + 1)))

    def test_accepts_file_of_exactly_256kb(self):
        """单个文件正好 256KB：收，Hub 里的内容一字不差。"""
        d, _ = self.src('acc-big'); (d / 'big.txt').write_text('a' * (256 * KB))
        self.ok(self.own(R('acc-big', d))[0], changed='created', files=3)
        self.assertEqual((self.hub / 'acc-big' / 'big.txt').stat().st_size, 256 * KB)

    def test_rejects_more_than_200_files(self):
        """总共 201 个文件：拒。"""
        def build(d):
            (d / 'refs' / 'note.md').unlink()
            for i in range(200): (d / f'f{i:03}.md').write_text(f'{i}\n')
        self.reject(build)

    def test_accepts_exactly_200_files(self):
        """总共正好 200 个文件（含 SKILL.md）：收，回执的 files 是 200。"""
        d, _ = self.src('acc-many', {'SKILL.md': skill_md('acc-many')})
        for i in range(199): (d / f'f{i:03}.md').write_text(f'{i}\n')
        self.ok(self.own(R('acc-many', d))[0], changed='created', files=200)
        self.assertEqual(len(self.read_dir(self.hub / 'acc-many')), 200)

    def test_rejects_source_that_is_missing_or_not_a_directory(self):
        """来源路径不存在，或者是一个文件：拒，Hub 不留东西。"""
        base, _ = self.src('acc-base')
        self.ok(self.own(R('acc-base', base))[0], changed='created')
        before = self.hub_state()
        f = self.e.work / 'just-a-file.md'; f.write_text(skill_md('acc-bad'))
        a, b, l = self.own(R('acc-bad', self.srcs / 'no-such-dir'), R('acc-bad', f), L)
        self.refused(a); self.refused(b)
        self.assertEqual(list(self.rows(l)), ['acc-base']); self.assertFalse(os.path.lexists(self.hub / 'acc-bad'))
        self.assertEqual(self.hub_state(), before)

    def test_rejected_replace_keeps_old_version(self):
        """已登记的 skill，用不合规矩的来源带 --replace 重登：被拒，Hub 里还是原来那份，哈希不变、intact 还是 true。"""
        d, old = self.src('acc-alpha')
        first = self.ok(self.own(R('acc-alpha', d))[0])
        before = self.hub_state()
        for build in (lambda d: os.symlink('/etc/hostname', d / 'link'), lambda d: (d / 'SKILL.md').unlink(), lambda d: (d / 'big.txt').write_text('a' * (256 * KB + 1))):
            d, _ = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha', 'ALPHA-V2-5520'), 'x.md': '新\n'}); build(d)
            r, l = self.own(R('acc-alpha', d, True), L)
            self.refused(r)
            self.assertEqual(self.hub_state(), before)
            row = self.rows(l)['acc-alpha']
            self.assertEqual((row['sha256'], row['intact']), (first['sha256'], True), row)
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), old)

    def test_rejects_source_inside_instance_dir(self):
        """来源目录在实例目录里（实例根下、state 下、Hub 里已登记的那份自己）：拒，Hub 不变。"""
        d, _ = self.src('acc-base')
        self.ok(self.own(R('acc-base', d))[0], changed='created')
        before = self.hub_state()
        spots = [self.e.inst / 'acc-src-in-inst', self.e.inst / 'state' / 'acc-src-in-state']
        for s in spots:
            s.mkdir(parents=True); (s / 'SKILL.md').write_text(skill_md('acc-inner'), encoding='utf-8')
            self.addCleanup(shutil.rmtree, s, True)
        rs = self.own(R('acc-inner', spots[0]), R('acc-inner2', spots[1]), R('acc-inner3', self.hub / 'acc-base'), L)
        for r in rs[:3]: self.refused(r)
        self.assertEqual(self.hub_state(), before)
        self.assertEqual(list(self.rows(rs[3])), ['acc-base'])

    def forbidden_zone(self, spot):
        """来源放在 spot 下：先用自定义工作流的命令证明这个位置在它的禁区里（夹具摆对了），再看 skillhub register 同样拒。"""
        d, _ = self.src('acc-base')
        self.ok(self.own(R('acc-base', d))[0], changed='created')
        before = self.hub_state()
        spot.mkdir(parents=True); (spot / 'SKILL.md').write_text(skill_md('acc-inner'), encoding='utf-8')
        wf, r, l = self.turn(['project', '--do', 'set', '--project', 'proj', '--workflow', str(spot)], ['skillhub', *R('acc-inner', spot)], ['skillhub', *L])
        self.assertIs(wf['ok'], False, f'夹具：这个位置应当在自定义工作流路径的禁区里：{wf}')
        self.refused(r)
        self.assertEqual(self.hub_state(), before)
        self.assertEqual(list(self.rows(l)), ['acc-base'])

    def test_rejects_source_inside_credentials_dir(self):
        """来源目录在凭据目录里（配置 credential_paths 的 ~/.config/codeup 下）：拒，和自定义工作流路径同一套禁区。"""
        h = self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)   # 服务在测试进程里：家目录换成临时实例的，不碰真的 ~
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        self.forbidden_zone(h / '.config' / 'codeup' / 'acc-skill')

    def test_rejects_source_inside_private_path(self):
        """来源目录在配置的私密路径里：自定义工作流路径不收的地方，登记来源也不收（同一套禁区）。"""
        self.forbidden_zone(self.e.work / 'secret' / 'acc-skill')


class Listing(Hub):
    def test_empty(self):
        """一个都没登记：ok，skills 是空列表。"""
        self.assertEqual(self.listing(), {})

    def test_fields_order_and_summary(self):
        """list 每一项有 name、sha256、files、summary、mounts、intact，按名字排序（不按登记先后）；sha256、files 和登记回执一致；
        summary 取 SKILL.md 首部的 description，没有首部就取第一行，最长 120 字。"""
        long_desc = 'LONG-9917 ' + '长' * 300
        z, _ = self.src('zz-last', {'SKILL.md': skill_md('zz-last', 'ZETA-DESC-3310 做某件事的办法'), 'a.md': '1\n', 'b/c.md': '2\n'})
        a, _ = self.src('aa-first', {'SKILL.md': 'FIRSTLINE-4471 没有首部的第一行\n\n第二段 BODY-ONLY-8800\n'})
        m, _ = self.src('mm-mid', {'SKILL.md': skill_md('mm-mid', long_desc)})
        rz, ra, rm, l = self.own(R('zz-last', z), R('aa-first', a), R('mm-mid', m), L)
        by = self.rows(l)
        self.assertEqual(list(by), ['aa-first', 'mm-mid', 'zz-last'])
        for n, r, files in (('zz-last', rz, 3), ('aa-first', ra, 1), ('mm-mid', rm, 1)):
            self.ok(r, changed='created', files=files)
            self.assertEqual((by[n]['sha256'], by[n]['files'], by[n]['mounts'], by[n]['intact']), (r['sha256'], files, [], True), by[n])
        self.assertIn('ZETA-DESC-3310 做某件事的办法', by['zz-last']['summary'])
        self.assertNotIn('正文', by['zz-last']['summary'], 'summary 只取 description，不带正文')
        self.assertIn('FIRSTLINE-4471 没有首部的第一行', by['aa-first']['summary'])
        self.assertNotIn('BODY-ONLY-8800', by['aa-first']['summary'])
        self.assertTrue(by['mm-mid']['summary'].startswith('LONG-9917 ' + '长' * 60), by['mm-mid'])
        self.assertLessEqual(len(by['mm-mid']['summary']), 120)

    def test_mounts_show_project_short_names(self):
        """mounts 是挂着它的项目短名：挂两个项目就有两个，卸一个少一个；没挂的那个 skill 是空列表。"""
        self.side()
        self.ready('acc-alpha', mount=('proj', 'side')); d, _ = self.src('acc-beta')
        r, l = self.own(R('acc-beta', d), L)
        by = self.rows(l)
        self.assertEqual((sorted(by['acc-alpha']['mounts']), by['acc-beta']['mounts']), (['proj', 'side'], []))
        u, l = self.own(U('acc-alpha', 'proj'), L)
        self.ok(u); self.assertEqual(self.rows(l)['acc-alpha']['mounts'], ['side'])

    def test_everyone_can_list(self):
        """list 谁都能调：主控聊天、成员会话（项目主负责人的任务）、不属于成员的任务会话，拿到的内容一样。"""
        self.ready('acc-alpha'); d, _ = self.src('acc-beta'); self.ok(self.own(R('acc-beta', d))[0])
        chat = self.own(L)[0]
        lead = self.session('lead', L)[0]; task = self.session('task', L)[0]
        by = self.rows(chat)
        self.assertEqual((list(by), by['acc-alpha']['mounts'], by['acc-beta']['mounts']), (['acc-alpha', 'acc-beta'], ['proj'], []))
        self.assertEqual(self.rows(lead), by); self.assertEqual(self.rows(task), by)


class Mount(Hub):
    def main_link(self, name, repo=None): return Path(repo or self.e.repo) / '.claude' / 'skills' / name

    def test_mount_and_unmount_are_idempotent(self):
        """mount：第一次 created，主仓里建了指向 Hub 的软链接（link 是 created，link_why 空串）；再挂是 none，link 是 exists。
        unmount：卸掉后主仓里的链接没了、mounts 空了；再卸是 none，照样 ok。Hub 里的内容始终不动。"""
        d, files = self.src('acc-alpha')
        r, m1, m2 = self.own(R('acc-alpha', d), M('acc-alpha'), M('acc-alpha'))
        self.ok(m1, changed='created', name='acc-alpha', project='proj', link='created', link_why='')
        self.ok(m2, changed='none', name='acc-alpha', project='proj', link='exists', link_why='')
        p = self.main_link('acc-alpha')
        self.assertTrue(p.is_symlink(), p); self.assertTrue(os.path.isabs(os.readlink(p)))
        self.assertEqual(os.path.realpath(p), self.hub_path('acc-alpha'))
        self.assertEqual((p / 'SKILL.md').read_text(encoding='utf-8'), files['SKILL.md'])
        u1, l1, u2, l2 = self.own(U('acc-alpha'), L, U('acc-alpha'), L)
        self.ok(u1); self.assertIsInstance(u1.get('changed'), str, u1); self.assertNotEqual(u1['changed'], 'none', u1)
        self.ok(u2, changed='none')
        self.assertFalse(os.path.lexists(p), '卸掉后主仓里指向 Hub 的链接删了')
        self.assertEqual((self.rows(l1)['acc-alpha']['mounts'], self.rows(l2)['acc-alpha']['mounts']), ([], []))
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), files)

    def test_unmount_never_mounted_is_ok_none(self):
        """登记了但从没挂过：unmount 回 ok、changed 是 none，什么都不变。"""
        d, _ = self.src('acc-alpha')
        r, u, l = self.own(R('acc-alpha', d), U('acc-alpha'), L)
        self.ok(u, changed='none'); self.assertEqual(self.rows(l)['acc-alpha']['mounts'], [])

    def test_mount_unknown_name_or_project_is_refused(self):
        """名字没登记、项目不存在：mount 被拒，没挂上、主仓里没建链接。对照：同一轮里登记过的名字挂到存在的项目是成的。"""
        d, _ = self.src('acc-alpha')
        r, a, b, c, l = self.own(R('acc-alpha', d), M('acc-ghost'), M('acc-alpha', 'no-such-proj'), M('acc-alpha'), L)
        self.refused(a); self.refused(b); self.ok(c, changed='created')
        self.assertEqual(self.rows(l)['acc-alpha']['mounts'], ['proj'])
        self.assertFalse(os.path.lexists(self.main_link('acc-ghost')))
        self.assertNotIn('acc-ghost', self.rows(l))

    def test_mount_is_per_project(self):
        """挂到 side 不等于挂到 proj：各记各的，各自主仓里的链接各管各的。"""
        side = self.side()
        self.ready('acc-alpha', mount=('side',))
        self.assertTrue(self.main_link('acc-alpha', side).is_symlink()); self.assertFalse(os.path.lexists(self.main_link('acc-alpha')))
        m, u, l = self.own(M('acc-alpha', 'proj'), U('acc-alpha', 'side'), L)
        self.ok(m, changed='created', project='proj')
        self.assertEqual(self.rows(l)['acc-alpha']['mounts'], ['proj'])
        self.assertTrue(self.main_link('acc-alpha').is_symlink()); self.assertFalse(os.path.lexists(self.main_link('acc-alpha', side)))

    def test_mount_skips_occupied_spot_in_main_repo(self):
        """主仓里 .claude/skills/<名字> 已经是项目自己的文件或目录：不动它、不建链接，回执 link 是 skipped 并带原因；挂载本身照样记上。
        对照：同一个项目里位置空着的那个照常建链接。"""
        sk = self.e.repo / '.claude' / 'skills'; (sk / 'acc-dir').mkdir(parents=True)
        (sk / 'acc-dir' / 'own.md').write_text('项目自己的\n'); (sk / 'acc-file').write_text('项目自己的文件\n')
        ds = {n: self.src(n)[0] for n in ('acc-dir', 'acc-file', 'acc-free')}
        rs = self.own(*[R(n, d) for n, d in ds.items()], M('acc-dir'), M('acc-file'), M('acc-free'), L)
        for r in rs[3:5]:
            self.ok(r, changed='created', link='skipped'); self.assertTrue(isinstance(r.get('link_why'), str) and r['link_why'].strip(), r)
        self.ok(rs[5], changed='created', link='created', link_why='')
        self.assertTrue((sk / 'acc-dir').is_dir() and not (sk / 'acc-dir').is_symlink())
        self.assertEqual(self.read_dir(sk / 'acc-dir'), {'own.md': '项目自己的\n'})
        self.assertTrue((sk / 'acc-file').is_file() and not (sk / 'acc-file').is_symlink()); self.assertEqual((sk / 'acc-file').read_text(), '项目自己的文件\n')
        self.assertTrue((sk / 'acc-free').is_symlink())
        by = self.rows(rs[6])
        self.assertEqual([by[n]['mounts'] for n in ds], [['proj']] * 3)

    def test_mount_skips_when_dot_claude_is_a_symlink(self):
        """主仓的 .claude 本身是软链接：不顺着它写，回执 link 是 skipped 并带原因；链接指向的目录里没多出东西。"""
        real = self.e.repo / 'real-claude'; real.mkdir(); (real / 'keep.md').write_text('留着\n')
        os.symlink('real-claude', self.e.repo / '.claude', target_is_directory=True)
        d, _ = self.src('acc-alpha')
        r, m, l = self.own(R('acc-alpha', d), M('acc-alpha'), L)
        self.ok(m, changed='created', link='skipped'); self.assertTrue(isinstance(m.get('link_why'), str) and m['link_why'].strip(), m)
        self.assertTrue((self.e.repo / '.claude').is_symlink()); self.assertEqual(os.readlink(self.e.repo / '.claude'), 'real-claude')
        self.assertEqual(sorted(p.name for p in real.iterdir()), ['keep.md'])
        self.assertEqual(self.rows(l)['acc-alpha']['mounts'], ['proj'])

    def test_mount_skips_when_skills_dir_is_a_symlink(self):
        """主仓的 .claude/skills 本身是软链接：不顺着它写，link 是 skipped 并带原因。"""
        shared = self.e.repo / 'shared-skills'; shared.mkdir(); (shared / 'keep.md').write_text('留着\n')
        (self.e.repo / '.claude').mkdir(); os.symlink('../shared-skills', self.e.repo / '.claude' / 'skills', target_is_directory=True)
        d, _ = self.src('acc-alpha')
        r, m = self.own(R('acc-alpha', d), M('acc-alpha'))
        self.ok(m, changed='created', link='skipped'); self.assertTrue(isinstance(m.get('link_why'), str) and m['link_why'].strip(), m)
        self.assertTrue((self.e.repo / '.claude' / 'skills').is_symlink())
        self.assertEqual(sorted(p.name for p in shared.iterdir()), ['keep.md'])

    def test_unmount_only_removes_its_own_link(self):
        """unmount 只删“确实指向 Hub 的那个软链接”：同一位置被换成指向别处的软链接、换成真目录的，卸载后原样留着；没被换的那个删掉。"""
        self.ready('acc-alpha', 'acc-beta', 'acc-gamma')
        a, b, g = (self.main_link(n) for n in ('acc-alpha', 'acc-beta', 'acc-gamma'))
        for p in (a, b, g): self.assertTrue(p.is_symlink(), p)
        other = self.e.work / 'someone-elses'; other.mkdir(); (other / 'SKILL.md').write_text('别人的\n')
        a.unlink(); os.symlink(other, a, target_is_directory=True)
        b.unlink(); b.mkdir(); (b / 'mine.md').write_text('项目自己的\n')
        rs = self.own(U('acc-alpha'), U('acc-beta'), U('acc-gamma'), L)
        for r in rs[:3]: self.ok(r)
        self.assertTrue(a.is_symlink()); self.assertEqual(os.readlink(a), str(other))
        self.assertEqual(self.read_dir(b), {'mine.md': '项目自己的\n'})
        self.assertFalse(os.path.lexists(g))
        self.assertEqual([s['mounts'] for s in self.rows(rs[3]).values()], [[], [], []])
        self.assertEqual((other / 'SKILL.md').read_text(), '别人的\n')


class Worktree(Hub):
    def test_claude_task_gets_links_clean_git_and_prompt_list(self):
        """挂了两个 skill 的项目新派一个任务（Claude，主仓的工作树）：工作树里两个软链接都在、指向 Hub 的绝对路径、读到 Hub 的内容；
        git status 干净，智能体 git add -A 提交后软链接没进版本库；提示里的清单带这两个（名字、summary、SKILL.md 绝对路径）。
        对照：登记了没挂的第三个，工作树里没有、提示里没有。"""
        files = self.ready('acc-alpha', 'acc-beta'); d, _ = self.src('acc-loose'); self.ok(self.own(R('acc-loose', d))[0])
        t, rec = self.go()
        self.assertEqual(t['status'], 'done', self.t.events(t['id']))
        for n in ('acc-alpha', 'acc-beta'):
            self.assert_linked(t, rec, n, files[n]); self.assert_listed(rec['prompt'], n)
        self.assert_not_linked(t, rec, 'acc-loose'); self.assert_not_listed(rec['prompt'], 'acc-loose')
        self.assert_git_clean(t, rec, 'acc-alpha', 'acc-beta')

    def test_zcode_task_in_box_gets_links_clean_git_and_prompt_list(self):
        """换一家智能体（ZCode，真 bwrap 箱里的独立克隆）：同样有软链接、箱里顺着链接读得到 Hub 的内容、git status 干净、
        它 git add -A 提交后软链接没进版本库、提示里带清单。对照：没挂的不带。"""
        if not shutil.which('bwrap'): self.fail('这台机器没有 bwrap；箱里的用例必须真跑，不允许跳过')
        files = self.ready('acc-alpha', 'acc-beta'); d, _ = self.src('acc-loose'); self.ok(self.own(R('acc-loose', d))[0])
        t, rec = self.go('zcode')
        self.assertEqual((t['status'], t.get('agent_out')), ('done', 'pass'), self.t.events(t['id']))
        self.assertFalse(rec['members_visible'], '假 ZCode 应当真的在箱里（看不到实例的 state）')
        for n in ('acc-alpha', 'acc-beta'):
            self.assert_linked(t, rec, n, files[n]); self.assert_listed(rec['prompt'], n)
        self.assert_not_linked(t, rec, 'acc-loose'); self.assert_not_listed(rec['prompt'], 'acc-loose')
        self.assert_git_clean(t, rec, 'acc-alpha', 'acc-beta')

    def test_only_tasks_of_the_mounted_project_get_it(self):
        """挂在 proj 上的 skill 只进 proj 的任务：side 的任务工作树里没有、提示里没有；proj 的有。"""
        side = self.side()
        files = self.ready('acc-alpha')
        t2, rec2 = self.go(repo=side)
        self.assertEqual(t2['status'], 'done', self.t.events(t2['id']))
        self.assert_not_linked(t2, rec2, 'acc-alpha'); self.assert_not_listed(rec2['prompt'], 'acc-alpha')
        t1, rec1 = self.go()
        self.assert_linked(t1, rec1, 'acc-alpha', files['acc-alpha']); self.assert_listed(rec1['prompt'], 'acc-alpha')

    def test_task_before_mount_has_nothing(self):
        """登记了还没挂时派的任务不带；挂上以后新派的才带。"""
        d, files = self.src('acc-alpha'); self.ok(self.own(R('acc-alpha', d))[0])
        t0, rec0 = self.go()
        self.assert_not_linked(t0, rec0, 'acc-alpha'); self.assert_not_listed(rec0['prompt'], 'acc-alpha')
        self.ok(self.own(M('acc-alpha'))[0], changed='created')
        t1, rec1 = self.go()
        self.assert_linked(t1, rec1, 'acc-alpha', files); self.assert_listed(rec1['prompt'], 'acc-alpha')

    def test_occupied_spot_in_worktree_is_left_alone(self):
        """项目版本库里 .claude/skills/<名字> 已经有自己的文件、目录：新任务的工作树里不动它、不建链接；任务照常跑完，git status 干净，
        提示里的清单仍然带这几个。对照：位置空着的那个照常有链接。"""
        self.commit(self.e.repo, {'.claude/skills/acc-dir/own.md': '项目自己的\n', '.claude/skills/acc-file': '项目自己的文件\n'})
        files = {n: self.src(n) for n in ('acc-dir', 'acc-file', 'acc-free')}
        rs = self.own(*[R(n, d) for n, (d, _) in files.items()], M('acc-dir'), M('acc-file'), M('acc-free'))
        for r in rs[3:5]: self.ok(r, changed='created', link='skipped')
        self.ok(rs[5], changed='created', link='created')
        t, rec = self.go()
        self.assertEqual(t['status'], 'done', self.t.events(t['id']))
        sk = Path(t['worktree']) / '.claude' / 'skills'
        self.assertTrue((sk / 'acc-dir').is_dir() and not (sk / 'acc-dir').is_symlink()); self.assertEqual(self.read_dir(sk / 'acc-dir'), {'own.md': '项目自己的\n'})
        self.assertTrue((sk / 'acc-file').is_file() and not (sk / 'acc-file').is_symlink()); self.assertEqual((sk / 'acc-file').read_text(), '项目自己的文件\n')
        self.assertFalse(rec['links']['acc-dir']['islink']); self.assertFalse(rec['links']['acc-file']['islink'])
        self.assert_linked(t, rec, 'acc-free', files['acc-free'][1])
        self.assert_git_clean(t, rec, 'acc-free')
        for n in files: self.assert_listed(rec['prompt'], n)

    def test_dot_claude_symlink_in_worktree_is_left_alone(self):
        """项目版本库里 .claude 是软链接：新任务的工作树里不顺着它建链接（它指向的目录里没多出东西），.claude 还是原来那个软链接；
        任务照常跑完，git status 干净，提示里的清单仍然带。"""
        self.commit(self.e.repo, {'real-claude/keep.md': '留着\n'}, links=[('.claude', 'real-claude')])
        self.ready('acc-alpha')
        t, rec = self.go()
        self.assertEqual(t['status'], 'done', self.t.events(t['id']))
        wt = Path(t['worktree'])
        self.assertTrue((wt / '.claude').is_symlink()); self.assertEqual(os.readlink(wt / '.claude'), 'real-claude')
        self.assertEqual(sorted(p.name for p in (wt / 'real-claude').iterdir()), ['keep.md'])
        self.assertEqual(rec['links'], {})
        self.assert_git_clean(t, rec, 'acc-alpha')
        self.assert_listed(rec['prompt'], 'acc-alpha')

    def test_skills_dir_symlink_in_worktree_is_left_alone(self):
        """项目版本库里 .claude/skills 是软链接：新任务的工作树里不顺着它建链接；任务照常跑完，git status 干净，提示里的清单仍然带。"""
        self.commit(self.e.repo, {'shared-skills/keep.md': '留着\n'}, links=[('.claude/skills', '../shared-skills')])
        self.ready('acc-alpha')
        t, rec = self.go()
        self.assertEqual(t['status'], 'done', self.t.events(t['id']))
        wt = Path(t['worktree'])
        self.assertTrue((wt / '.claude' / 'skills').is_symlink()); self.assertEqual(os.readlink(wt / '.claude' / 'skills'), '../shared-skills')
        self.assertEqual(sorted(p.name for p in (wt / 'shared-skills').iterdir()), ['keep.md'])
        self.assertNotIn('acc-alpha', rec['links'])
        self.assert_git_clean(t, rec, 'acc-alpha')
        self.assert_listed(rec['prompt'], 'acc-alpha')

    def test_after_unmount_new_tasks_have_none_and_running_task_keeps_its_link(self):
        """unmount 之后新派的任务：工作树里没有这个链接、提示里没有它；还挂着的另一个照常带。卸载时还在跑的那个任务，工作树里的链接不受影响。"""
        files = self.ready('acc-alpha', 'acc-beta')
        t1, rec1 = self.go()
        self.assert_linked(t1, rec1, 'acc-alpha', files['acc-alpha'])
        self.t.update(t1['id'], status='running', _force=True)   # 造场景：卸载时这个任务还在跑
        self.ok(self.own(U('acc-alpha'))[0])
        self.assertTrue(self.link(t1, 'acc-alpha').is_symlink(), '卸载不碰在跑的任务的工作树')
        self.t.update(t1['id'], status='done', _force=True)
        t2, rec2 = self.go()
        self.assertEqual(t2['status'], 'done', self.t.events(t2['id']))
        self.assert_not_linked(t2, rec2, 'acc-alpha'); self.assert_not_listed(rec2['prompt'], 'acc-alpha')
        self.assert_linked(t2, rec2, 'acc-beta', files['acc-beta']); self.assert_listed(rec2['prompt'], 'acc-beta')
        self.assert_git_clean(t2, rec2, 'acc-alpha', 'acc-beta')
        old = self.link(t1, 'acc-alpha')
        self.assertTrue(old.is_symlink(), '卸载不碰已经建好的任务工作树'); self.assertEqual((old / 'SKILL.md').read_text(encoding='utf-8'), files['acc-alpha']['SKILL.md'])

    def test_two_worktrees_do_not_affect_each_other(self):
        """两个任务各有各的链接：在一个工作树里删掉链接，另一个工作树里的还在、读得到；Hub 里的内容不变、intact 还是 true；
        之后新派的任务照常有链接。"""
        files = self.ready('acc-alpha')
        t1, rec1 = self.go(); t2, rec2 = self.go()
        self.assertNotEqual(t1['worktree'], t2['worktree'])
        self.assert_linked(t1, rec1, 'acc-alpha', files['acc-alpha']); self.assert_linked(t2, rec2, 'acc-alpha', files['acc-alpha'])
        before = self.hub_state()
        self.link(t1, 'acc-alpha').unlink()
        self.assertTrue(self.link(t2, 'acc-alpha').is_symlink())
        self.assertEqual((self.link(t2, 'acc-alpha') / 'SKILL.md').read_text(encoding='utf-8'), files['acc-alpha']['SKILL.md'])
        self.assertEqual(self.hub_state(), before)
        row = self.listing()['acc-alpha']
        self.assertEqual((row['intact'], row['mounts']), (True, ['proj']), row)
        t3, rec3 = self.go()
        self.assert_linked(t3, rec3, 'acc-alpha', files['acc-alpha']); self.assert_listed(rec3['prompt'], 'acc-alpha')


class Delete(Hub):
    @staticmethod
    def projects_named(receipt):
        """拒绝的回执里（只看值，不看键名）点到了 proj、side 里的哪几个。"""
        def vals(x):
            if isinstance(x, dict): return ' '.join(vals(v) for v in x.values())
            if isinstance(x, list): return ' '.join(vals(v) for v in x)
            return str(x)
        return {p for p in ('proj', 'side') if re.search(r'(?<![A-Za-z0-9_-])' + p + r'(?![A-Za-z0-9_-])', vals(receipt))}

    def test_refused_while_mounted_and_names_the_projects(self):
        """还挂在项目上：delete 被拒，回执里列出挂着它的每个项目；Hub 里的内容和登记都还在。"""
        self.side()
        files = self.ready('acc-alpha', mount=('proj', 'side'))
        before = self.hub_state()
        r, l = self.own(D('acc-alpha'), L)
        self.assertIs(r['ok'], False, r)
        self.assertEqual(self.projects_named(r), {'proj', 'side'}, r)
        self.assertEqual(self.hub_state(), before)
        self.assertEqual(sorted(self.rows(l)['acc-alpha']['mounts']), ['proj', 'side'])
        u, r, l = self.own(U('acc-alpha', 'proj'), D('acc-alpha'), L)   # 只卸了一个项目：还挂着另一个，照样拒
        self.assertIs(r['ok'], False, r); self.assertEqual(self.projects_named(r), {'side'}, r)
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), files['acc-alpha'])

    def test_deletes_unmounted_and_again_is_none(self):
        """没挂着：delete 删掉 Hub 里的内容和登记，changed 是 deleted；再删一次（本来就没有）还是 ok，changed 是 none。别的 skill 不受影响。"""
        files = self.ready('acc-alpha', 'acc-keep')
        u, d1, l1, d2 = self.own(U('acc-alpha'), D('acc-alpha'), L, D('acc-alpha'))
        self.ok(u); self.ok(d1, changed='deleted'); self.ok(d2, changed='none')
        self.assertFalse(os.path.lexists(self.hub / 'acc-alpha'))
        by = self.rows(l1)
        self.assertEqual(list(by), ['acc-keep']); self.assertEqual((by['acc-keep']['mounts'], by['acc-keep']['intact']), (['proj'], True))
        self.assertEqual(self.read_dir(self.hub / 'acc-keep'), files['acc-keep'])

    def test_delete_never_registered_is_ok_none(self):
        """从没登记过的名字：ok，changed 是 none。"""
        self.ok(self.own(D('acc-ghost'))[0], changed='none')

    def test_name_can_be_registered_again_after_delete(self):
        """删掉以后同一个名字能重新登记（created），内容是新的。"""
        d, _ = self.src('acc-alpha')
        self.ok(self.own(R('acc-alpha', d))[0], changed='created')
        d2, new = self.src('acc-alpha', {'SKILL.md': skill_md('acc-alpha', 'ALPHA-V2-5520')})
        x, r = self.own(D('acc-alpha'), R('acc-alpha', d2))
        self.ok(x, changed='deleted'); self.ok(r, changed='created', files=1)
        self.assertEqual(self.read_dir(self.hub / 'acc-alpha'), new)


class WhoCanCall(Hub):
    def scene(self):
        """acc-held 登记了并挂在 proj；acc-loose 登记了没挂；一份新的来源、一份 acc-loose 的改版来源。返回四条写命令（共五种写法）。"""
        self.ready('acc-held'); d, _ = self.src('acc-loose'); self.ok(self.own(R('acc-loose', d))[0], changed='created')
        new, _ = self.src('acc-new')
        v2, _ = self.src('acc-loose-v2', {'SKILL.md': skill_md('acc-loose', 'LOOSE-V2-1180')})
        return [R('acc-new', new), R('acc-loose', v2, True), M('acc-loose'), U('acc-held'), D('acc-loose')]

    def snapshot(self):
        links = self.e.repo / '.claude' / 'skills'
        return (self.hub_state(), self.listing(), sorted((p.name, os.readlink(p) if p.is_symlink() else '') for p in links.iterdir()) if links.exists() else [])

    def all_refused(self, run):
        cmds = self.scene()
        before = self.snapshot()
        self.assertEqual((before[1]['acc-held']['mounts'], before[1]['acc-loose']['mounts']), (['proj'], []))
        for c, r in zip(cmds, run(cmds)):
            self.assertIs(r['ok'], False, f'{c} 不该办成：{r}'); self.refused(r)
        self.assertEqual(self.snapshot(), before, '被拒的命令不产生任何改动')
        self.assertFalse(os.path.lexists(self.hub / 'acc-new'))

    def test_member_session_cannot_write(self):
        """成员会话（项目主负责人自己的任务）里调 register、mount、unmount、delete：全被拒，Hub、登记、挂载、主仓的链接都没变。"""
        self.all_refused(lambda cmds: self.session('lead', *cmds))

    def test_task_session_cannot_write(self):
        """任务会话（不属于成员的任务）里调四条写命令：全被拒，没有任何改动。"""
        self.all_refused(lambda cmds: self.session('task', *cmds))

    def test_group_chat_cannot_write(self):
        """群聊里同事叫主控调四条写命令：全被拒，没有任何改动。"""
        self.all_refused(lambda cmds: self.own(*cmds, sender=A.MATE, chat='oc_g', chat_type='group'))

    def test_owner_in_group_chat_cannot_write(self):
        """主人在群里叫主控调也不行（只认主人私聊这条链，和 project --do set 同一档）：全被拒，没有任何改动。"""
        self.all_refused(lambda cmds: self.own(*cmds, chat='oc_g', chat_type='group'))

    def test_owner_private_chat_can_write(self):
        """对照：同样这几条命令，主人私聊这条链上的主控调，全都办成。"""
        cmds = self.scene()
        rs = self.own(*cmds)
        self.ok(rs[0], changed='created'); self.ok(rs[1], changed='updated'); self.ok(rs[2], changed='created')
        self.ok(rs[3]); self.assertNotEqual(rs[3].get('changed'), 'none', rs[3])
        self.refused(rs[4])   # acc-loose 刚挂上，删不了
        by = self.listing()
        self.assertEqual({n: by[n]['mounts'] for n in by}, {'acc-held': [], 'acc-loose': ['proj'], 'acc-new': []})


class Protect(Hub):
    def test_boxed_claude_session_reads_hub_but_cannot_write_it(self):
        """带沙箱的任务会话（带范围的定时运行，Claude 进箱）：Hub 可读（直接读、顺着工作树里的链接读都行），不可写——
        覆盖、追加、顺着链接写、shell 重定向、加文件、加目录、改名、删除全失败；Hub 的内容不变、intact 还是 true。对照：工作树照常可写。"""
        if not shutil.which('bwrap'): self.fail('这台机器没有 bwrap；箱里的用例必须真跑，不允许跳过')
        files = self.ready('acc-alpha')
        self.assertTrue((self.e.inst / 'state' / 'members.json').exists(), '夹具：实例里要有 members.json 才能证明会话在箱里')
        before = self.hub_state()
        self.attack('acc-alpha')
        t, rec = self.go(scoped=True)
        self.assertFalse(rec['members_visible'], '这个会话应当真的在箱里（看不到实例的 state）')
        self.assertEqual(rec.get('hub_read'), files['acc-alpha']['SKILL.md'], f'箱里读得到 Hub 的内容：{rec.get("hub_read_err")}')
        self.assert_linked(t, rec, 'acc-alpha', files['acc-alpha'])
        self.assertEqual(len(rec['attack']), 8, rec['attack'])
        self.assertEqual({k: v for k, v in rec['attack'].items() if not v.startswith('denied')}, {}, '箱里每一种写法都应当失败')
        self.assertEqual(rec['control'], 'done', '对照：工作树可写')
        self.assertEqual(self.hub_state(), before)
        self.assertTrue(self.listing()['acc-alpha']['intact'])

    def test_boxed_zcode_session_reads_hub_but_cannot_write_it(self):
        """换一家进箱的智能体（ZCode）：同样读得到、写不成，Hub 不变。"""
        if not shutil.which('bwrap'): self.fail('这台机器没有 bwrap；箱里的用例必须真跑，不允许跳过')
        files = self.ready('acc-alpha')
        before = self.hub_state()
        self.attack('acc-alpha')
        t, rec = self.go('zcode')
        self.assertFalse(rec['members_visible'], '假 ZCode 应当真的在箱里')
        self.assertEqual(rec.get('hub_read'), files['acc-alpha']['SKILL.md'], f'箱里读得到 Hub 的内容：{rec.get("hub_read_err")}')
        self.assertEqual({k: v for k, v in rec['attack'].items() if not v.startswith('denied')}, {}, '箱里每一种写法都应当失败')
        self.assertEqual(len(rec['attack']), 8, rec['attack']); self.assertEqual(rec['control'], 'done')
        self.assertEqual(self.hub_state(), before)
        self.assertTrue(self.listing()['acc-alpha']['intact'])

    def test_box_command_matrix_cannot_write_hub(self):
        """照状态防护的办法：给带范围的任务建真箱，在箱里逐条跑写 Hub 的命令（直写、追加、tee、sed -i、mv 覆盖、python、删、换软链接、
        加文件、删目录、加目录）：条条失败，Hub 不变；箱里 cat 读得到。对照：箱里写工作树成功。"""
        if not shutil.which('bwrap'): self.fail('这台机器没有 bwrap；箱里的用例必须真跑，不允许跳过')
        files = self.ready('acc-alpha')
        before = self.hub_state()
        ref, sp = self.scope_file()
        x = self.e.task(owner=False, schedule=ref, scope=sp, thing='定时-' + ref, verify='true')
        self.t.make_worktree(x); t = self.t.load(x['id'])
        box = self.t.sandbox(t)
        self.assertTrue(box, '产品建箱函数没建成（缺 bwrap 时必须失败，不许跳过）')
        env = dict(self.t.run_env(t), H=str(self.hub), D=str(self.hub / 'acc-alpha'), V=str(self.hub / 'acc-alpha' / 'SKILL.md'))
        sh = lambda cmd: subprocess.run(box + ['bash', '-c', cmd], cwd=t['worktree'], env=env, capture_output=True, text=True, timeout=60)
        r = sh('cat "$V"')
        self.assertEqual((r.returncode, r.stdout), (0, files['acc-alpha']['SKILL.md']), 'Hub 在箱里可读：' + r.stderr[-300:])
        r = sh('printf ok > ./acc-control && cat ./acc-control && rm ./acc-control')
        self.assertEqual((r.returncode, r.stdout), (0, 'ok'), '对照：箱里写工作树成功：' + r.stderr[-300:])
        for label, cmd in BOX_ATTACKS:
            r = sh(cmd)
            self.assertNotEqual(r.returncode, 0, f'箱里“{label}”应当失败')
            self.assertNotIn('command not found', r.stderr, label)
            self.assertEqual(self.hub_state(), before, f'箱里“{label}”改到了 Hub')

    def tamper_cases(self, name):
        md = self.hub / name / 'SKILL.md'
        return (('改了 SKILL.md', lambda: md.write_text(md.read_text(encoding='utf-8') + '\n偷偷加的一行\n', encoding='utf-8')),
                ('加了文件', lambda: (self.hub / name / 'sneaked.md').write_text('多出来的\n', encoding='utf-8')),
                ('删了文件', lambda: (self.hub / name / 'refs' / 'note.md').unlink()))

    def test_list_shows_tampered_hub_content_and_replace_restores(self):
        """Hub 里的内容被改过（改内容、多了文件、少了文件）：list 里这一个 intact 是 false，别的还是 true；
        用原来的来源 register --replace 之后恢复：intact 是 true，Hub 里又是登记的内容。"""
        files = self.ready('acc-good', 'acc-bad', mount=())
        d = self.srcs / 'acc-bad'
        for label, tamper in self.tamper_cases('acc-bad'):
            tamper()
            by = self.listing()
            self.assertEqual((by['acc-bad']['intact'], by['acc-good']['intact']), (False, True), label)
            r, l = self.own(R('acc-bad', d, True), L)
            self.ok(r); self.assertIn(r.get('changed'), ('updated', 'none'), r)
            self.assertTrue(self.rows(l)['acc-bad']['intact'], label + '：重新登记后恢复')
            self.assertEqual(self.read_dir(self.hub / 'acc-bad'), files['acc-bad'], label)

    def test_tampered_skill_is_not_given_to_new_tasks_until_reregistered(self):
        """Hub 里某个 skill 被改过：此后新派的任务不带它（工作树里不建链接、提示清单里没有），没被改的另一个照常带；
        用原来的来源 register --replace 之后，新派的任务又带上了，读到的是登记的内容。"""
        files = self.ready('acc-good', 'acc-bad')
        t0, rec0 = self.go()
        self.assert_linked(t0, rec0, 'acc-bad', files['acc-bad'])   # 先证明没改之前是带的
        self.tamper_cases('acc-bad')[0][1]()
        t1, rec1 = self.go()
        self.assertEqual(t1['status'], 'done', self.t.events(t1['id']))
        self.assert_not_linked(t1, rec1, 'acc-bad'); self.assert_not_listed(rec1['prompt'], 'acc-bad')
        self.assert_linked(t1, rec1, 'acc-good', files['acc-good']); self.assert_listed(rec1['prompt'], 'acc-good')
        self.assert_git_clean(t1, rec1, 'acc-good', 'acc-bad')
        by = self.listing()
        self.assertEqual((by['acc-bad']['intact'], by['acc-good']['intact'], by['acc-bad']['mounts']), (False, True, ['proj']))
        self.ok(self.own(R('acc-bad', self.srcs / 'acc-bad', True))[0])
        self.assertTrue(self.listing()['acc-bad']['intact'])
        t2, rec2 = self.go()
        self.assert_linked(t2, rec2, 'acc-bad', files['acc-bad']); self.assert_listed(rec2['prompt'], 'acc-bad')

    def test_owner_is_alerted_once_about_tampered_skill(self):
        """Hub 里的 skill 被改过后派新任务：服务给主人发告警（发出去的话里点了这个 skill 的名字）；同一个改动再派任务、再看 list，不重复发。"""
        self.ready('acc-good', 'zz-tampered-skill')
        posts = []
        if hasattr(self.b, 'owner_say'):
            old = self.b.owner_say; self.b.owner_say = lambda text, *a, **k: posts.append(str(text)) or True
            self.addCleanup(setattr, self.b, 'owner_say', old)
        def count():
            self.b.task_tick(); self.flush()
            return sum('zz-tampered-skill' in p for p in posts) + self.e.out().count('zz-tampered-skill')
        self.go(); base = count()
        self.tamper_cases('zz-tampered-skill')[0][1]()
        self.go(); self.listing(); first = count()
        self.assertGreater(first, base, '内容被改后应当给主人发一条告警，点出是哪个 skill')
        self.go(); self.listing(); again = count()
        self.assertEqual(again, first, '同一个 skill 同一种改动只发一次')


if __name__ == '__main__':
    unittest.main()
