"""模式包格式 yonty.pack/v1 的验收测试（docs/packs.md）：tasks.py pack --do validate 校验一个包目录，tasks.py pack --do plan 出启用计划。
两条命令都只读，回执一行 JSON；只有主人私聊这条链上的主控能调。

Input:  test_ops_cmds.Harness 的临时实例；测试用的包在临时目录里现造（full_pack 是各节都写了的合规包，tiny_pack 只有必填项，再逐项改坏）；
        app/packs/ 下四个样例只测“校验通过、能出计划”；假的 agy、devin 是临时目录里的脚本，每次被执行都在 calls.jsonl 记一行；命令走真的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按规范写、只走这两条命令，不 import 实现；每条测试的文档串带对应的规则编号；内容全是虚构的，不联网
"""
import copy, hashlib, json, os, re, shutil, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC  # noqa: E402
import test_team as TT  # noqa: E402
from test_acc_agent_discover import FAKE, AGY_MODELS, DEVIN_MODELS  # noqa: E402

PID = 'acc-demo'
FREE, FREE2, AGY_A = 'swe-2-high', 'swe-2-1-max', 'gemini-4-neon-high'   # 假 devin 清单里两个免费的；假 agy 清单里的一个
SAMPLES = Path(os.path.realpath(Path(__file__).parent.parent / 'app' / 'packs'))
CODES = {'E_PACK_DIR', 'E_PACK_JSON', 'E_PACK_LAYOUT', 'E_SCHEMA', 'E_UNKNOWN_FIELD', 'E_MISSING_FIELD', 'E_TYPE', 'E_VALUE', 'E_LOCALE', 'E_UNSUPPORTED',
         'E_VAR_UNKNOWN', 'E_VAR_SECRET', 'E_COND', 'E_REF', 'E_DUP', 'E_AGENT', 'E_FILE', 'E_KEY_LEN', 'E_FEATURE', 'E_ANSWERS', 'E_ANSWER_UNKNOWN',
         'E_ANSWER_MISSING', 'E_ANSWER_TYPE', 'E_AGENT_UNAVAILABLE', 'E_LIMIT'}
OPS = ('skill_register', 'skill_mount', 'file_seed', 'prompt_write', 'action_register', 'member_upsert', 'project_set', 'hook_add', 'trigger_upsert', 'healthcheck_run')
PLAN_KEYS = {'id', 'version', 'answers', 'agents', 'steps', 'needs_approval', 'digest'}
APPROVAL_KINDS = {'skill_content', 'file_seed', 'prompt_write', 'action_register', 'member_permission', 'persona_content', 'agent_choice',
                  'project_workflow', 'webhook_source', 'trigger_command', 'run_policy', 'trigger_brief', 'healthcheck_command'}
AGENT_KEYS = ('agent', 'model', 'effort', 'recommended', 'fell_back', 'tried', 'prefer', 'fallback')
FULL_OPS = ['skill_register', 'skill_register', 'skill_mount', 'file_seed', 'file_seed', 'prompt_write', 'prompt_write', 'action_register',
            'member_upsert', 'member_upsert', 'project_set', 'hook_add', 'trigger_upsert', 'trigger_upsert', 'trigger_upsert', 'healthcheck_run']


def L(zh, en=None): return {'zh-CN': zh, 'en-US': en or 'EN text'}


def tiny_pack():
    """只有必填项的合规包（en-US 不写，回退 zh-CN）。"""
    return {'schema': 'yonty.pack/v1', 'id': PID, 'version': '1.2.3', 'source': {'type': 'local', 'publisher': '验收'},
            'i18n': {'zh-CN': {'name': '验收小包', 'summary': '给验收测试用的最小包', 'audience': '写测试的人'}}}, {}


def full_pack():
    """各节都写了的合规包：清单（dict）和包内文件（相对路径 → 正文）。问题下标：0 repo 1 nick 2 mode 3 extras 4 hook_secret 5 runner 6 deep；
    成员：0 lead 1 worker；触发器：0 daily 1 on-push 2 worker-tick 3 lite-only；体检：0 member 1 trigger 2 project 3 skill 4 mcp 5 command 6 member(worker)。"""
    agent2 = {'prefer': 'devin', 'fallback': ['claude'], 'model': {'devin': FREE2, 'claude': 'sonnet'}, 'effort': {'devin': 'high', 'claude': 'low'}}
    m = {
        'schema': 'yonty.pack/v1', 'id': PID, 'version': '1.2.3',
        'source': {'type': 'local', 'publisher': '验收', 'uri': 'https://example.invalid/acc-demo'},
        'i18n': {'zh-CN': {'name': '验收样包', 'summary': '给验收测试用的包', 'audience': '写测试的人'},
                 'en-US': {'name': 'Acceptance pack', 'summary': 'A pack for acceptance tests', 'audience': 'Test authors'}},
        'requires': {'min_bot': '5.0.0', 'features': ['skillhub/v1', 'webhook/v1', 'actions/v1']},
        'setup_questions': [
            {'key': 'repo', 'type': 'path', 'required': True, 'target': 'project.repo', 'question': L('装在哪个仓库？')},
            {'key': 'nick', 'type': 'string', 'default': '小助', 'question': L('成员叫什么？')},
            {'key': 'mode', 'type': 'choice', 'default': 'full', 'question': L('走哪一档？'),
             'options': [{'value': 'full', 'label': L('全套')}, {'value': 'lite', 'label': L('精简')}]},
            {'key': 'extras', 'type': 'boolean', 'default': True, 'question': L('要不要执行成员？')},
            {'key': 'hook_secret', 'type': 'secret_file', 'required': False, 'target': 'secret_file.gh', 'question': L('签名密钥文件在哪？')},
            {'key': 'runner', 'type': 'agent', 'default': 'claude', 'question': L('文案用谁？')},
            {'key': 'deep', 'type': 'string', 'required': False, 'default': '深', 'when': 'mode == full', 'question': L('全套时走多深？')},
        ],
        'vars': {'greeting': '你好-VAR', 'tier': 'gold'},
        'agent_policy': {'coding': dict(copy.deepcopy(agent2), note=L('写代码的活')), 'writing': {'prefer': '{{runner}}', 'fallback': []}},
        'members': [
            {'key': 'lead', 'name': '{{nick}}负责人', 'repo': '{{repo}}', 'line': '{{nick}}主线', 'kind': '常驻', 'goal': '照看 {{greeting}}',
             'intro': L('INTRO-LEAD 项目负责人'), 'objective': L('OBJ-LEAD 拆活收证据'), 'persona_file': 'members/lead.md', 'title': '负责人', 'session': '接着',
             'token': {'warm_min': 30, 'cache_ttl': '1h', 'warm_compact': True},
             'agent': {'prefer': 'claude', 'fallback': [], 'model': {'claude': 'sonnet'}, 'effort': 'medium'},
             'permissions': {'tools': ['Read', 'Grep'], 'read': ['/opt/acc-data'], 'mcp': ['{{greeting}}-mcp'], 'devices': [], 'actions': ['acc-ping'],
                             'to': '主人', 'why': L('WHY-LEAD 要读项目外的数据')},
             'never': ['NEVER-A 不合并', 'NEVER-B 不发版'], 'parent': '主人'},
            {'key': 'worker', 'name': '{{nick}}执行', 'template': '执行', 'repo': '{{repo}}', 'intro': L('INTRO-WORKER 干活的'), 'objective': L('OBJ-WORKER 做最小改动'),
             'persona_file': {'zh-CN': 'members/worker.zh.md', 'en-US': 'members/worker.en.md'}, 'session': '新开', 'agent': copy.deepcopy(agent2),
             'permissions': {'tools': ['Read'], 'to': '成员 {{nick}}负责人'}, 'parent': 'lead', 'enabled_when': 'extras'},
        ],
        'triggers': [
            {'key': 'daily', 'member': 'lead', 'type': 'schedule', 'when': 'cron 0 9 * * *', 'name': '{{nick}}·日报', 'title': '每天的日报',
             'brief_file': {'zh-CN': 'briefs/daily.zh.md', 'en-US': 'briefs/daily.en.md'}, 'session': '新开', 'to': '主人',
             'verify': 'test -d {{repo}}', 'probe': 'git -C {{repo}} status --short', 'probe_every': '10 分钟',
             'policy': {'budget_usd': 5, 'quiet': {'if_exactly': '安静B', 'then': 'record_only'}}},
            {'key': 'on-push', 'member': 'lead', 'type': 'webhook', 'source': 'gh', 'match': 'push', 'brief_file': 'briefs/push.md'},
            {'key': 'worker-tick', 'member': 'worker', 'type': 'schedule', 'when': '每 2 小时', 'name': '{{nick}}·巡检', 'brief_file': 'briefs/push.md'},
            {'key': 'lite-only', 'member': 'lead', 'type': 'schedule', 'when': '每 1 天', 'name': '{{nick}}·精简', 'brief_file': 'briefs/push.md', 'enabled_when': 'mode == lite'},
        ],
        'webhook_sources': [{'key': 'gh', 'kind': 'github', 'rate': 30, 'why': L('WHY-HOOK 收推送事件')}],
        'skills': [{'name': 'wf-skill', 'source': 'skills/wf-skill', 'mount': False}, {'name': 'helper-skill', 'source': 'skills/helper-skill'}],
        'project': {'repo': '{{repo}}', 'lead': 'lead', 'workflow': 'skillhub:wf-skill', 'accept_agent': 'claude'},
        'prompts': [{'key': 'goal', 'target': {'kind': 'project', 'project': '{{project}}'}, 'file': 'prompts/goal.md'},
                    {'key': 'role-note', 'target': {'kind': 'role', 'name': '评审'}, 'file': 'prompts/role.md', 'enabled_when': 'tier == gold'}],
        'actions': [{'key': 'ping', 'name': 'acc-ping', 'file': 'actions/ping.json'}],
        'files': [{'key': 'rules', 'path': 'ACC_RULES.md', 'content_file': 'seed/rules.md'},
                  {'key': 'notes', 'path': 'docs/ACC_NOTES.md', 'content_file': 'seed/notes.md', 'if_missing': False}],
        'policy': {'budget_usd': 3, 'dedupe': 'service', 'quiet': {'if_exactly': '安静A', 'then': 'record_only'}},
        'healthcheck': [
            {'type': 'member', 'key': 'lead', 'expect': {'status': 'active', 'agent_connected': True}},
            {'type': 'trigger', 'key': 'daily', 'expect': {'status': 'active'}},
            {'type': 'project', 'expect': {'workflow': 'skillhub:wf-skill', 'lead': 'lead'}},
            {'type': 'skill', 'name': 'helper-skill', 'expect': {'mounted': True}},
            {'type': 'mcp', 'name': '{{greeting}}-mcp', 'expect': {'allowed_to_member': 'lead'}},
            {'type': 'command', 'run': 'git -C {{repo}} rev-parse --is-inside-work-tree', 'expect': {'exit': 0, 'contains': 'true'}},
            {'type': 'member', 'key': 'worker', 'expect': {'status': 'active'}, 'enabled_when': 'extras'},
        ],
        'uninstall': {'mode': 'disable', 'members': 'retire', 'triggers': 'stop', 'prompts': 'remove', 'files': 'keep', 'project': {'clear': ['workflow', 'lead']},
                      'keep': ['member_archive', 'task_history'], 'note': L('停用不动仓库里的文件')},
    }
    f = {
        'members/lead.md': 'LEAD-PERSONA 我是{{nick}}，在 {{project}} 干活。{{greeting}}',
        'members/worker.zh.md': 'WORKER-ZH {{nick}}', 'members/worker.en.md': 'WORKER-EN {{nick}}',
        'briefs/daily.zh.md': 'BRIEF-ZH 看 {{repo}} 的 {{mode}}', 'briefs/daily.en.md': 'BRIEF-EN look at {{repo}} in {{mode}}',
        'briefs/push.md': 'PUSH-BRIEF {{nick}}',
        'prompts/goal.md': 'GOAL-PROMPT {{greeting}} {{project}}', 'prompts/role.md': 'ROLE-PROMPT',
        'actions/ping.json': json.dumps({'script': 'echo PING-{{nick}}-{{not_a_var}}', 'params': {}, 'danger': '', 'why': '只读'}, ensure_ascii=False),
        'seed/rules.md': 'SEED-RULES {{nick}} {{project}}', 'seed/notes.md': 'SEED-NOTES',
        'skills/wf-skill/SKILL.md': '---\nname: wf-skill\ndescription: 验收用的工作流 skill\n---\nWF {{not_a_var}} {{nick}}\n',
        'skills/helper-skill/SKILL.md': '---\nname: helper-skill\ndescription: 验收用的 skill\n---\nHELPER\n',
        'skills/helper-skill/references/a.md': 'REF {{also_not_a_var}}\n',
    }
    return m, f


def _walk(m, path):
    for k in path: m = m[k]
    return m
def put(*a):
    """改坏的一步：put(路径…, 值) 把清单里这个位置写成这个值。"""
    *path, v = a
    return lambda m, f: _walk(m, path[:-1]).__setitem__(path[-1], copy.deepcopy(v))
def drop(*path): return lambda m, f: _walk(m, path[:-1]).__delitem__(path[-1])
def push(*a):
    *path, v = a
    return lambda m, f: _walk(m, path).append(copy.deepcopy(v))
def twin(key, i=0, **over):
    """把清单里某个数组的第 i 项再抄一份放到末尾（造重复 key）。"""
    return lambda m, f: m[key].append(dict(copy.deepcopy(m[key][i]), **over))
def body(rel, text): return lambda m, f: f.__setitem__(rel, text)
def both(*muts): return lambda m, f: [x(m, f) for x in muts]


class PackBase(OC.Harness):
    """底座，本身没有测试：假的智能体程序、造包、调 pack 命令、核对回执。"""
    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-pack-')); self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for n in ('agy', 'devin'):
            p = self.fdir / n
            p.write_text(FAKE % {'py': sys.executable, 'dir': str(self.fdir)}); p.chmod(0o755)
        (self.fdir / 'agy.models').write_text(AGY_MODELS)
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        new_path = f'{self.fdir}:{os.environ["PATH"]}'
        old = os.environ['PATH']; os.environ['PATH'] = new_path; self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = new_path
        self.set_agents({})
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix='yb-acc-pack-'))); self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.repo = str(self.e.repo)
        self.secret = self.tmp / 'SECRETPATHZZ-hook.key'; self.secret.write_text('SECRETBODYZZ-0123456789\n')
        self._tok = self._plain = None; self._n = 0

    # ---- 夹具：智能体的场景（写法同 test_acc_agent_choice）----
    def set_agents(self, agents):
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8')); cfg['tasks']['agents'] = json.loads(json.dumps(agents))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.t.T['agents'] = json.loads(json.dumps(agents))
    def cmd(self, text): return self.b.service_command(self.e.ev(text))
    def requery(self): self.cmd('/agents refresh')
    def ready(self):
        """agy、devin 都能用：主人用 /agents default 定了模型。假程序在这里被执行过，之后“没再被执行”才有意义。"""
        self.assertIn(AGY_A, self.cmd(f'/agents default agy {AGY_A}'))
        self.assertIn(FREE, self.cmd(f'/agents default devin {FREE}'))
        self.requery()
        self.assertGreater(len(self.rows()), 0, '夹具：主人查清单时假程序应当被执行过')
    def devin_down(self):
        """devin 掉了登录：不可用。"""
        (self.fdir / 'devin.auth').write_text('Not logged in. Run devin auth login\n'); self.requery()
    def rows(self):
        f = self.fdir / 'calls.jsonl'
        return f.read_text().splitlines() if f.exists() else []
    def snap(self):
        """实例的配置、状态目录、任务目录、登记的动作和常驻提示词现在的内容，加上项目仓库里有哪些文件。"""
        out = {'config.json': (self.e.inst / 'config.json').read_bytes()}
        for root in (self.e.inst / 'state', Path(self.t.T['root']), self.e.inst / 'actions', self.e.inst / 'prompts'):
            for p in sorted(root.rglob('*')) if root.exists() else []:
                if p.is_file() and not p.is_symlink(): out[str(p)] = p.read_bytes()
        out['repo'] = sorted(str(p) for p in self.e.repo.rglob('*') if '.git' not in p.parts)
        return out

    # ---- 夹具：造包 ----
    def mk(self, m, f=None, raw=None):
        """把清单和文件写成一个新的包目录。raw 给了就原样当 pack.json（str 或 bytes），None 表示不写 pack.json。"""
        self._n += 1
        d = self.tmp / f'pk{self._n}'; d.mkdir()
        for rel, text in (f or {}).items():
            p = d / rel; p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text) if isinstance(text, bytes) else p.write_text(text, encoding='utf-8')
        if raw is None and m is not None: raw = json.dumps(m, ensure_ascii=False, indent=1)
        if raw is not None: (d / 'pack.json').write_bytes(raw if isinstance(raw, bytes) else raw.encode('utf-8'))
        return d
    def build(self, base, *muts):
        m, f = full_pack() if base == 'full' else tiny_pack()
        for x in muts: x(m, f)
        return self.mk(m, f)
    def full(self, *muts): return self.build('full', *muts)
    def tiny(self, *muts): return self.build('tiny', *muts)
    def ans(self, **kw): return dict({'repo': self.repo, 'hook_secret': str(self.secret)}, **kw)

    # ---- 夹具：调命令 ----
    def lead(self): return self.e.lead_task() or self.e.wake_lead()
    def call(self, do, d, answers=None, stdin='', who='chat', extra=(), strict=True):
        """谁（chat 主人私聊里主控的那一轮、lead 成员的任务、task 不属于成员的任务）跑 python3 tasks.py pack --do …（真子进程）。
        返回回执（dict），原文留在 self.raw。回执必须是标准输出里的一行 JSON；失败回执的 errors 形状固定、已排好序、不带 plan；命令期间假程序一次都不许被执行。"""
        args = ['pack', '--do', do, '--dir', str(d), *extra]
        if answers is not None:
            self._n += 1
            af = self.tmp / f'answers{self._n}.json'
            af.write_text(answers if isinstance(answers, str) else json.dumps(answers, ensure_ascii=False), encoding='utf-8')
            args += ['--answers-file', str(af)]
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
        try: r = self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())
        self.raw = r.stdout
        said = f'tasks.py {" ".join(args)} 的输出：{r.stdout[:3000]!r} {r.stderr[-600:]!r}'
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        if len(lines) != 1: self.fail('回执应当是标准输出里的一行 JSON（P-242）。' + said)
        try: rec = json.loads(lines[0])
        except ValueError: self.fail('回执不是 JSON（P-242）。' + said)
        if not isinstance(rec, dict) or not isinstance(rec.get('ok'), bool): self.fail('回执应当是带 ok（true/false）的对象（P-242）。' + said)
        self.assertEqual(self.rows()[len(before):], [], '这条命令只读，不许起智能体程序：假的命令行程序被执行了')
        if strict and not rec['ok']:
            errs = rec.get('errors')
            self.assertTrue(isinstance(errs, list) and errs, '失败回执带非空的 errors 数组（P-242、P-281）。' + said)
            for x in errs:
                self.assertEqual(set(x) if isinstance(x, dict) else x, {'path', 'code', 'msg'}, '每个错误只有 path、code、msg 三项（P-241）。' + said)
                for k in ('path', 'code', 'msg'): self.assertIsInstance(x[k], str, said)
                self.assertIn(x['code'], CODES, '错误码都在规范第 16 节的表里。' + said)
                self.assertTrue(x['msg'].strip(), 'msg 是一句人能读的话（P-241）。' + said)
            keys = [(x['path'], x['code']) for x in errs]
            self.assertEqual(keys, sorted(keys), '错误按 path 排序，同 path 按 code（P-240）。' + said)
            self.assertNotIn('plan', rec, '失败不出部分计划（P-280）。' + said)
        return rec
    def validate(self, d, **kw): return self.call('validate', d, **kw)
    def good(self, d, answers='default', **kw):
        """出计划并要求成功，返回 plan。"""
        rec = self.call('plan', d, answers=self.ans() if answers == 'default' else answers, **kw)
        self.assertIs(rec['ok'], True, rec)
        self.assertIsInstance(rec.get('plan'), dict, rec)
        self.assert_plan_shape(rec['plan'])
        return rec['plan']

    # ---- 夹具：核对 ----
    @staticmethod
    def pairs(rec): return [(x['code'], x['path']) for x in rec['errors']]
    @staticmethod
    def hit(rec, code, path):
        """errors 里有没有这个码（可给几个都算数的码）和这个 path；path 以 * 结尾按前缀比，None 不比。"""
        codes = (code,) if isinstance(code, str) else code
        return any(x['code'] in codes and (path is None or (x['path'].startswith(path[:-1]) if path.endswith('*') else x['path'] == path)) for x in rec['errors'])
    def bads(self, cases, base='full', via='validate', answers='default'):
        """把几处互不相干的改坏放进同一个包、调一次（P-240：一次报全部），每一处的（码, path）都要在 errors 里。cases：[(改法, 码, path)…]。"""
        d = self.build(base, *[c[0] for c in cases])
        rec = self.call(via, d, answers=None if via == 'validate' else (self.ans() if answers == 'default' else answers))
        self.assertIs(rec['ok'], False, rec)
        miss = [(c, p) for _, c, p in cases if not self.hit(rec, c, p)]
        self.assertEqual(miss, [], f'这些错误没报出来。实际报的：{self.pairs(rec)}')
        return rec
    def bad1(self, d, code, path=None, via='validate', **kw):
        rec = self.call(via, d, **kw)
        self.assertIs(rec['ok'], False, rec)
        self.assertTrue(self.hit(rec, code, path), f'应当报 {code} {path}。实际报的：{self.pairs(rec)}')
        return rec
    @staticmethod
    def args_of(plan, op): return [s['args'] for s in plan['steps'] if s['op'] == op]
    def one(self, plan, op, **match):
        got = [a for a in self.args_of(plan, op) if all(a.get(k) == v for k, v in match.items())]
        self.assertEqual(len(got), 1, f'应当正好有一个 {op} {match}：{self.args_of(plan, op)}')
        return got[0]
    def assert_plan_shape(self, plan):
        self.assertEqual(set(plan), PLAN_KEYS, 'plan 的字段（P-250）')
        self.assertIsInstance(plan['answers'], dict); self.assertIsInstance(plan['agents'], dict)
        self.assertIsInstance(plan['steps'], list); self.assertIsInstance(plan['needs_approval'], list)
        for s in plan['steps']:
            self.assertIn(s.get('op'), OPS, f'步骤的 op 只许是 17.2 词表里的：{s}'); self.assertIsInstance(s.get('args'), dict, s)
        for n in plan['needs_approval']:
            self.assertEqual(set(n), {'kind', 'ref', 'why'}, n); self.assertIn(n['kind'], APPROVAL_KINDS, n)
            self.assertTrue(n['ref'], 'ref 要带够主人判断的信息（P-250）')
        for k, v in plan['agents'].items():
            for f in AGENT_KEYS: self.assertIn(f, v, f'agents.{k} 缺 {f}（P-250）')
        self.assertRegex(plan['digest'], r'^sha256:[0-9a-f]{64}$')


class Validate(PackBase):
    # ================= 合规的包 =================
    def test_compliant_packs_validate(self):
        """P-242、P-012、P-243、P-155、P-172：合规的包校验成功，回执正好是 ok、id、version；en-US 可以不写；validate 不要答案（必填问题没答也过）；
        skill 目录和动作规格里的 {{没声明的键}} 不算错（它们不做替换）。"""
        self.assertEqual(self.validate(self.full()), {'ok': True, 'id': PID, 'version': '1.2.3'})
        self.assertEqual(self.validate(self.tiny()), {'ok': True, 'id': PID, 'version': '1.2.3'})

    def sample(self, name):
        d = SAMPLES / name
        m = json.loads((d / 'pack.json').read_text(encoding='utf-8'))
        self.assertEqual(self.validate(d), {'ok': True, 'id': name, 'version': m['version']})
        fill = {'path': self.repo, 'string': '验收时填的'}   # 只给没有默认值的必填问题填答案
        answers = {q['key']: fill[q['type']] for q in m.get('setup_questions', []) if 'default' not in q and q.get('required', True) and 'when' not in q}
        plan = self.good(d, answers)
        self.assert_plan_shape(plan)
        self.assertEqual((plan['id'], plan['version']), (name, m['version']))
        self.assertTrue(plan['steps'], '样例包的计划里应当有步骤')
        return plan
    def test_sample_default_division(self):
        """规范文末“样例按本规范校验通过”、P-250：样例 default-division 校验通过、能出计划。"""
        self.sample('default-division')
    def test_sample_gmail_summary(self):
        """规范文末“样例按本规范校验通过”、P-250：样例 gmail-summary 校验通过、能出计划。"""
        self.sample('gmail-summary')
    def test_sample_pr_morning_summary(self):
        """规范文末“样例按本规范校验通过”、P-250、P-251：样例 pr-morning-summary 校验通过、能出计划，触发器键是 pack:pr-morning-summary:morning。"""
        plan = self.sample('pr-morning-summary')
        self.assertEqual([a['key'] for a in self.args_of(plan, 'trigger_upsert')], ['pack:pr-morning-summary:morning'])
    def test_sample_software_factory(self):
        """规范文末“样例按本规范校验通过”、P-250：样例 software-factory 校验通过、能出计划。"""
        self.sample('software-factory')

    def test_boundary_values_are_accepted(self):
        """P-021、P-110、P-143、P-130、P-095、P-003、P-004：卡在上限上的值是合规的：id 40 字符、pack:<id>:<key> 正好 64 字符、rate 1 和 600、
        budget_usd 1000、never 20 项、单个文件正好 256 KB、文件总数正好 200。"""
        def edge(m, f):
            m['id'] = 'a' * 26; m['triggers'][0]['key'] = 'k' * 32; m['healthcheck'][1]['key'] = 'k' * 32   # 5 + 26 + 1 + 32 = 64
            m['webhook_sources'][0]['rate'] = 600; m['policy']['budget_usd'] = 1000; m['members'][0]['never'] = [f'不做第 {i} 件事' for i in range(20)]
            f['extra/big.txt'] = 'x' * (256 * 1024)
            for i in range(200 - len(f) - 1): f[f'extra/n{i:03d}.txt'] = 'x'
        d = self.full(edge)
        self.assertEqual(sum(1 for p in d.rglob('*') if p.is_file()), 200, '夹具：包里正好 200 个文件')
        self.assertEqual(self.validate(d), {'ok': True, 'id': 'a' * 26, 'version': '1.2.3'})
        self.assertIs(self.validate(self.full(put('id', 'a' * 40), put('webhook_sources', 0, 'rate', 1), put('triggers', [])  , put('healthcheck', [])))['ok'], True)

    # ================= --dir 和包的目录（第 2 节、E_PACK_DIR、E_PACK_JSON、E_PACK_LAYOUT）=================
    def test_dir_must_be_a_real_directory(self):
        """开头“--dir 的禁区”、E_PACK_DIR：--dir 不存在、是个文件、本身是软链接、上一级是软链接，都报 E_PACK_DIR；同一个包走真实路径是过的。validate 和 plan 一样。"""
        d = self.full()
        self.assertIs(self.validate(d)['ok'], True)
        (self.tmp / 'link').symlink_to(d); (self.tmp / 'real').mkdir(); shutil.copytree(d, self.tmp / 'real' / 'pk')
        (self.tmp / 'up').symlink_to(self.tmp / 'real')
        self.assertIs(self.validate(self.tmp / 'real' / 'pk')['ok'], True)
        for bad in (self.tmp / 'nowhere', d / 'pack.json', self.tmp / 'link', self.tmp / 'up' / 'pk'):
            with self.subTest(dir=bad.name):
                self.bad1(bad, 'E_PACK_DIR')
        self.bad1(self.tmp / 'link', 'E_PACK_DIR', via='plan', answers=self.ans())

    def test_dir_inside_instance_or_private_or_system_is_refused(self):
        """P-284、E_PACK_DIR：--dir 指到实例运行态（实例目录的 state/、logs/）、配置的私密目录、系统目录或家目录本身，都报 E_PACK_DIR，
        哪怕里面是个合规的包；家目录下面的普通项目目录可以用。"""
        d = self.full()
        self.assertIs(self.validate(d)['ok'], True)
        spots = [self.e.inst / 'state' / 'pk-acc', self.e.inst / 'logs' / 'pk-acc', self.e.work / 'secret' / 'pk-acc']
        for s in spots:
            s.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(d, s); self.addCleanup(shutil.rmtree, s, True)
        for bad in spots + [Path('/etc'), self.e.home]:
            with self.subTest(dir=str(bad)):
                self.bad1(bad, 'E_PACK_DIR')
        ordinary = self.e.home / 'ordinary-project' / 'pk'
        ordinary.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(d, ordinary)
        self.assertIs(self.validate(ordinary)['ok'], True)
        self.bad1(spots[0], 'E_PACK_DIR', via='plan', answers=self.ans())

    def test_pack_json_must_be_strict_json(self):
        """P-001、P-010、E_PACK_JSON：pack.json 缺失、尾随逗号、注释、重复键、NaN、Infinity、最外层不是对象、不是 UTF-8、超过 64 KB，都报 E_PACK_JSON；
        用空白垫到 6 万字节的同一份清单是过的。"""
        m, _ = tiny_pack(); good = json.dumps(m, ensure_ascii=False)
        self.assertIs(self.validate(self.mk(None, raw=good + ' ' * (60_000 - len(good.encode()))))['ok'], True)
        cases = {
            '缺失': None, '尾随逗号': good[:-1] + ',}', '注释': '// 注释\n' + good, '重复键': good[:-1] + ', "id": "again"}',
            'NaN': good[:-1] + ', "vars": {"a": NaN}}', 'Infinity': good[:-1] + ', "policy": {"budget_usd": Infinity}}',
            '数组': '[' + good + ']', '非 UTF-8': good.encode('gbk'), '超 64 KB': good + ' ' * (64 * 1024 + 1 - len(good.encode())),
        }
        for name, raw in cases.items():
            with self.subTest(case=name):
                self.bad1(self.mk(None, {'readme.md': 'x'}, raw=raw), 'E_PACK_JSON')

    def test_layout_links_and_special_files(self):
        """P-002、P-154、E_PACK_LAYOUT：包里有软链接（指文件、指目录、断的、在 skill 目录里的）、硬链接、命名管道，都报 E_PACK_LAYOUT。"""
        def soft(d): (d / 'x').symlink_to(d / 'members' / 'lead.md')
        def softdir(d): (d / 'xdir').symlink_to(d / 'members', target_is_directory=True)
        def dangling(d): (d / 'gone').symlink_to(d / 'no-such-file')
        def in_skill(d): (d / 'skills' / 'helper-skill' / 'link.md').symlink_to(d / 'skills' / 'helper-skill' / 'SKILL.md')
        def hard(d): os.link(d / 'members' / 'lead.md', d / 'members' / 'lead-again.md')
        def fifo(d): os.mkfifo(d / 'pipe')
        for make in (soft, softdir, dangling, in_skill, hard, fifo):
            with self.subTest(case=make.__name__):
                d = self.full(); make(d)
                self.bad1(d, 'E_PACK_LAYOUT')

    def test_layout_size_and_count_limits(self):
        """P-003、P-004、P-154、E_PACK_LAYOUT：单个文件 256 KB 多一个字节、skill 目录里的文件超 256 KB、文件总数 201 个、目录总数超过 200、
        目录深度超过 16 层，都报 E_PACK_LAYOUT。"""
        over = 'x' * (256 * 1024 + 1)
        self.bad1(self.full(body('extra/big.txt', over)), 'E_PACK_LAYOUT')
        self.bad1(self.full(body('skills/helper-skill/references/big.md', over)), 'E_PACK_LAYOUT')
        def many(m, f):
            for i in range(201 - len(f) - 1): f[f'extra/n{i:03d}.txt'] = 'x'
        d = self.full(many)
        self.assertEqual(sum(1 for p in d.rglob('*') if p.is_file()), 201, '夹具：包里正好 201 个文件')
        self.bad1(d, 'E_PACK_LAYOUT')

        d = self.full()
        for i in range(210): (d / 'extra' / f'dir{i:03d}').mkdir(parents=True)
        self.assertGreater(sum(1 for p in d.rglob('*') if p.is_dir()), 200, '夹具：目录总数超过 200')
        self.bad1(d, 'E_PACK_LAYOUT')

        d = self.full()
        deep = d / 'deep'
        for i in range(20):
            deep = deep / f'x{i:02d}'
        deep.mkdir(parents=True)
        self.bad1(d, 'E_PACK_LAYOUT')

    def test_every_input_gets_one_json_receipt(self):
        """P-303、P-242、P-004：实现层读到出乎意料的形状也收口成一行合法 JSON 回执，不把异常或 traceback 漏给调用方；
        文件名不能无损编码成 UTF-8 是包目录错误。"""
        d1 = self.full()
        (d1 / 'pack.json').unlink(); (d1 / 'pack.json').mkdir()
        d2 = self.tiny()
        fd = os.open(os.fsencode(str(d2)) + b'/bad-\xff.md', os.O_WRONLY | os.O_CREAT, 0o644)
        os.close(fd)
        for name, d, code in (('pack.json 是目录', d1, 'E_PACK_JSON'), ('文件名不是 UTF-8', d2, 'E_PACK_LAYOUT')):
            with self.subTest(case=name):
                rec = self.call('validate', d, strict=False)
                self.assertIs(rec.get('ok'), False, rec)
                errs = rec.get('errors')
                self.assertTrue(isinstance(errs, list) and errs, f'失败回执带非空 errors（P-303）：{rec}')
                for x in errs:
                    self.assertEqual(set(x) if isinstance(x, dict) else x, {'path', 'code', 'msg'}, x)
                self.assertTrue(any(x['code'] == code for x in errs), errs)
                self.assertNotIn('Traceback', self.outs[-1].stderr)

    # ================= 一次报全、排序（第 16 节）=================
    def test_reports_every_error_sorted_by_path(self):
        """P-240、P-241、P-242：一个包里六处错，一次全报出来；errors 按 path 字典序（清单里的先后顺序不是这个顺序）；每个错误只有 path、code、msg。"""
        m, f = tiny_pack()
        bad = {'zz_extra': 1, 'version': '1.0', 'id': 'Bad_ID', 'source': {'type': 'local'}, 'schema': m['schema'], 'i18n': m['i18n'],
               'members': [{'key': 'solo', 'name': '独行', 'repo': '/srv/x', 'intro': L('介绍')}], 'webhook_sources': [{'key': 'gh', 'rate': 0, 'why': L('收事件')}]}
        rec = self.validate(self.mk(bad, f))
        self.assertIs(rec['ok'], False, rec); self.assertEqual(set(rec), {'ok', 'errors'}, '失败回执只有 ok 和 errors（P-242）')
        want = [('E_VALUE', 'id'), ('E_MISSING_FIELD', 'members[0].objective'), ('E_MISSING_FIELD', 'source.publisher'), ('E_VALUE', 'version'),
                ('E_VALUE', 'webhook_sources[0].rate'), ('E_UNKNOWN_FIELD', 'zz_extra')]
        for w in want: self.assertIn(w, self.pairs(rec))
        got = [p for p in self.pairs(rec) if p in want]
        self.assertEqual(got, want, '按 path 排序')

    # ================= 严格模式（P-011）=================
    def test_unknown_field_at_every_level(self):
        """P-011、P-093、E_UNKNOWN_FIELD：规范没写的字段出现在任何一层都报 E_UNKNOWN_FIELD，path 指到那个字段（例子里的拼错 memebers 也在内）。"""
        spots = [(), ('source',), ('i18n', 'zh-CN'), ('requires',), ('setup_questions', 0), ('setup_questions', 2, 'options', 0), ('agent_policy', 'coding'),
                 ('members', 0), ('members', 0, 'permissions'), ('members', 0, 'token'), ('members', 1, 'agent'), ('triggers', 0), ('triggers', 0, 'policy'),
                 ('policy',), ('policy', 'quiet'), ('webhook_sources', 0), ('skills', 0), ('project',), ('prompts', 0), ('prompts', 0, 'target'),
                 ('actions', 0), ('files', 0), ('healthcheck', 0), ('healthcheck', 0, 'expect'), ('healthcheck', 5, 'expect'), ('uninstall',), ('uninstall', 'project')]
        def dotted(path):
            s = ''
            for k in path: s += f'[{k}]' if isinstance(k, int) else ('.' if s else '') + k
            return s
        cases = [(put(*p, 'zz_extra', 'x'), 'E_UNKNOWN_FIELD', dotted(p + ('zz_extra',))) for p in spots]
        cases += [(put('memebers', []), 'E_UNKNOWN_FIELD', 'memebers'), (put('members', 0, 'agent', 'note', L('成员的 agent 不许写 note')), 'E_UNKNOWN_FIELD', 'members[0].agent.note')]
        self.bads(cases)

    # ================= 第 14 节：不支持的写法 =================
    def test_unsupported_event_trigger(self):
        """P-112、P-220、E_UNSUPPORTED：触发器 type 写 event 报 E_UNSUPPORTED，path 指到 type。"""
        self.bads([(put('triggers', 3, 'type', 'event'), 'E_UNSUPPORTED', 'triggers[3].type')])

    def test_unsupported_install_fields(self):
        """P-174、P-221、E_UNSUPPORTED：包里任何位置出现安装命令字段（install、setup、postinstall、run_install）都报 E_UNSUPPORTED，path 指到那个字段。"""
        self.bads([(put('install', 'pip install x'), 'E_UNSUPPORTED', 'install'), (put('actions', 0, 'postinstall', 'make'), 'E_UNSUPPORTED', 'actions[0].postinstall'),
                   (put('skills', 0, 'setup', './setup.sh'), 'E_UNSUPPORTED', 'skills[0].setup'), (put('members', 0, 'run_install', 'npm i'), 'E_UNSUPPORTED', 'members[0].run_install')])

    def test_unsupported_trust_fields(self):
        """P-223、E_UNSUPPORTED：信任级别自称字段 trust_level、trusted、signed、signature 报 E_UNSUPPORTED。"""
        self.bads([(put(k, v), 'E_UNSUPPORTED', k) for k, v in (('trust_level', 'official'), ('trusted', True), ('signed', True), ('signature', 'abc'))])

    def test_unsupported_skill_mounts(self):
        """P-224、E_UNSUPPORTED：skill 自选挂载位置（mounts）报 E_UNSUPPORTED。"""
        self.bads([(put('skills', 1, 'mounts', ['.agents/skills/x']), 'E_UNSUPPORTED', 'skills[1].mounts')])

    def test_unsupported_payload_placeholder_in_bodies(self):
        """P-222、E_UNSUPPORTED：任务书、persona、常驻提示词、种子文件正文里写 {{payload.…}} 报 E_UNSUPPORTED，path 落在引用这个文件的字段上。"""
        self.bads([(body('briefs/daily.zh.md', '看 {{payload.title}}'), 'E_UNSUPPORTED', 'triggers[0].brief_file*'),
                   (body('members/lead.md', '人设 {{payload.sender}}'), 'E_UNSUPPORTED', 'members[0].persona_file*'),
                   (body('prompts/goal.md', '目标 {{payload.x}}'), 'E_UNSUPPORTED', 'prompts[0].file*'),
                   (body('seed/rules.md', '规矩 {{payload.y}}'), 'E_UNSUPPORTED', 'files[0].content_file*')])

    # ================= 顶层字段（第 4 节）=================
    def test_schema_value(self):
        """P-020、E_SCHEMA：schema 不是 yonty.pack/v1 报 E_SCHEMA，path 是 schema。"""
        self.bads([(put('schema', 'yonty.pack/v2'), 'E_SCHEMA', 'schema')], base='tiny')

    def test_required_top_level_fields(self):
        """P-020–P-024、E_MISSING_FIELD：顶层必填的 id、version、source、i18n 没写各报一条；schema 没写报 E_MISSING_FIELD。"""
        self.bads([(drop(k), 'E_MISSING_FIELD', k) for k in ('id', 'version', 'source', 'i18n')], base='tiny')
        self.bads([(drop('schema'), 'E_MISSING_FIELD', 'schema')], base='tiny')

    def test_required_fields_inside_sections(self):
        """P-040、P-041、P-043、P-052、P-053、P-071、P-087、P-088、P-113、P-114、P-116、P-118、P-144、P-150、P-160、P-166、P-167、P-172、P-176、P-177、P-210、
        E_MISSING_FIELD：各节的必填字段没写，各报一条，path 指到缺的那个字段。"""
        self.bads([(drop(*p), 'E_MISSING_FIELD', s) for p, s in (
            (('source', 'publisher'), 'source.publisher'), (('i18n', 'zh-CN', 'summary'), 'i18n.zh-CN.summary'),
            (('setup_questions', 1, 'question'), 'setup_questions[1].question'), (('setup_questions', 2, 'options'), 'setup_questions[2].options'),
            (('agent_policy', 'coding', 'prefer'), 'agent_policy.coding.prefer'), (('members', 0, 'objective'), 'members[0].objective'),
            (('members', 1, 'intro'), 'members[1].intro'),
            (('triggers', 0, 'when'), 'triggers[0].when'), (('triggers', 2, 'name'), 'triggers[2].name'), (('triggers', 3, 'brief_file'), 'triggers[3].brief_file'),
            (('triggers', 1, 'source'), 'triggers[1].source'), (('webhook_sources', 0, 'why'), 'webhook_sources[0].why'), (('skills', 1, 'name'), 'skills[1].name'),
            (('project', 'repo'), 'project.repo'), (('prompts', 0, 'file'), 'prompts[0].file'), (('prompts', 1, 'target'), 'prompts[1].target'),
            (('actions', 0, 'file'), 'actions[0].file'), (('files', 0, 'path'), 'files[0].path'), (('files', 1, 'content_file'), 'files[1].content_file'),
            (('healthcheck', 0, 'type'), 'healthcheck[0].type'))])

    def test_permissions_why_required_for_outside_access(self):
        """P-106、E_MISSING_FIELD：read、mcp、devices、actions 任一非空又没写 why，报 E_MISSING_FIELD，path 是 members[0].permissions.why。"""
        self.bads([(drop('members', 0, 'permissions', 'why'), 'E_MISSING_FIELD', 'members[0].permissions.why')])

    def test_wrong_json_types(self):
        """P-026–P-036、P-055、P-072、P-092、P-095、P-130、P-143、P-152、P-178、P-013、P-217、E_TYPE：JSON 类型不对报 E_TYPE（含把布尔当数字、把数字当布尔、
        语言对象写成字符串）。"""
        self.bads([(put(*p, v), 'E_TYPE', s) for p, v, s in (
            (('agent_policy', 'coding', 'fallback'), 'claude', 'agent_policy.coding.fallback'), (('prompts',), {}, 'prompts'),
            (('setup_questions', 3, 'required'), 'yes', 'setup_questions[3].required'), (('skills', 1, 'mount'), 'yes', 'skills[1].mount'),
            (('webhook_sources', 0, 'rate'), '30', 'webhook_sources[0].rate'), (('vars', 'tier'), 5, 'vars.tier'), (('members', 0, 'never'), '不合并', 'members[0].never'),
            (('members', 0, 'token', 'warm_min'), '30', 'members[0].token.warm_min'), (('files', 1, 'if_missing'), 1, 'files[1].if_missing'),
            (('policy', 'budget_usd'), '3', 'policy.budget_usd'), (('triggers', 0, 'policy', 'budget_usd'), True, 'triggers[0].policy.budget_usd'),
            (('i18n', 'zh-CN', 'name'), 7, 'i18n.zh-CN.name'), (('members', 0, 'intro'), '只写了一句中文', 'members[0].intro'),
            (('healthcheck', 5, 'expect', 'exit'), '0', 'healthcheck[5].expect.exit'), (('healthcheck', 0, 'expect', 'agent_connected'), 'yes', 'healthcheck[0].expect.agent_connected'),
            (('uninstall', 'keep'), 'task_history', 'uninstall.keep'), (('source',), 'local', 'source'))])

    def test_bad_enums_and_patterns(self):
        """P-021、P-022、P-040、P-051、P-054、P-056、P-074、P-080、P-082、P-085、P-091、P-119、P-131、P-132、P-142、P-150、P-166、P-171、P-181、P-182、P-186、P-187、
        P-210、P-212、P-213、E_VALUE：不合枚举、不合正则的值报 E_VALUE，path 指到那个字段。"""
        self.bads([(put(*p, v), 'E_VALUE', s) for p, v, s in (
            (('id',), 'Bad_ID', 'id'), (('version',), '1.0', 'version'), (('source', 'type'), 'store', 'source.type'),
            (('setup_questions', 1, 'type'), 'number', 'setup_questions[1].type'), (('setup_questions', 2, 'default'), 'nope', 'setup_questions[2].default'),
            (('setup_questions', 0, 'target'), 'project.name', 'setup_questions[0].target'), (('agent_policy', 'coding', 'effort'), 'ultra', 'agent_policy.coding.effort'),
            (('members', 0, 'agent', 'effort'), {'claude': 'ultra'}, 'members[0].agent.effort*'), (('members', 1, 'key'), 'Bad_Key', 'members[1].key'),
            (('members', 0, 'template'), '打杂', 'members[0].template'), (('members', 0, 'kind'), '临时', 'members[0].kind'), (('members', 0, 'session'), '重开', 'members[0].session'),
            (('triggers', 0, 'session'), '重开', 'triggers[0].session'), (('policy', 'dedupe'), 'magic', 'policy.dedupe'), (('policy', 'quiet', 'then'), 'drop', 'policy.quiet.then'),
            (('triggers', 0, 'policy', 'dedupe'), ['service', 'magic'], 'triggers[0].policy.dedupe*'), (('webhook_sources', 0, 'kind'), 'jwt', 'webhook_sources[0].kind'),
            (('webhook_sources', 0, 'name'), 'Bad Name', 'webhook_sources[0].name'), (('skills', 1, 'name'), 'Bad Name', 'skills[1].name'),
            (('prompts', 0, 'target', 'kind'), 'member', 'prompts[0].target.kind'), (('actions', 0, 'name'), '_bad', 'actions[0].name'),
            (('uninstall', 'mode'), 'purge', 'uninstall.mode'), (('uninstall', 'members'), 'delete', 'uninstall.members'), (('uninstall', 'project', 'clear'), ['repo'], 'uninstall.project.clear*'),
            (('uninstall', 'keep'), ['everything'], 'uninstall.keep*'), (('healthcheck', 0, 'expect', 'status'), 'sleeping', 'healthcheck[0].expect.status'),
            (('healthcheck', 1, 'expect', 'status'), 'paused', 'healthcheck[1].expect.status'), (('healthcheck', 3, 'type'), 'ping', 'healthcheck[3].type'))])

    def test_out_of_range_values(self):
        """P-013、P-027、P-041、P-042、P-043、P-044、P-053、P-086、P-090、P-095、P-130、P-143、P-217、E_VALUE：越界的数、超长或为空的字符串、项数超限报 E_VALUE。"""
        self.bads([(put(*p, v), 'E_VALUE', s) for p, v, s in (
            (('webhook_sources', 0, 'rate'), 0, 'webhook_sources[0].rate'), (('policy', 'budget_usd'), 0, 'policy.budget_usd'),
            (('triggers', 0, 'policy', 'budget_usd'), 1001, 'triggers[0].policy.budget_usd'), (('source', 'publisher'), '', 'source.publisher'),
            (('source', 'uri'), 'u' * 501, 'source.uri'), (('i18n', 'en-US', 'summary'), 's' * 301, 'i18n.en-US.summary'), (('i18n', 'zh-CN', 'name'), '名' * 81, 'i18n.zh-CN.name'),
            (('requires', 'min_bot'), 'five', 'requires.min_bot'), (('vars', 'tier'), 'v' * 501, 'vars.tier'),
            (('setup_questions', 1, 'question', 'zh-CN'), '', 'setup_questions[1].question*'), (('members', 1, 'objective', 'zh-CN'), '长' * 2001, 'members[1].objective*'),
            (('setup_questions', 2, 'options'), [{'value': f'v{i}', 'label': L('选项')} for i in range(20)] + [{'value': 'full', 'label': L('全套')}], 'setup_questions[2].options'),
            (('members', 0, 'never'), [f'不做第 {i} 件事' for i in range(21)], 'members[0].never'), (('members', 0, 'title'), '衔' * 41, 'members[0].title'),
            (('members', 0, 'goal'), 'g' * 201, 'members[0].goal'), (('healthcheck', 5, 'run'), 'x' * 501, 'healthcheck[5].run'))])
        self.bads([(put(*p, v), c, s) for p, v, c, s in (
            (('webhook_sources', 0, 'rate'), 601, 'E_VALUE', 'webhook_sources[0].rate'), (('policy', 'budget_usd'), -1, 'E_VALUE', 'policy.budget_usd'),
            (('version',), '01.2.3', 'E_VALUE', 'version'), (('id',), 'a' * 41, 'E_VALUE', 'id'), (('vars', 'Bad-Key'), 'x', 'E_VALUE', 'vars*'),
            (('files', 0, 'path'), '../escape.md', 'E_VALUE', 'files[0].path'), (('files', 1, 'path'), '/abs.md', 'E_VALUE', 'files[1].path'))])

    # ================= 语言（P-007、P-012）=================
    def test_locale_tags(self):
        """P-007、P-012、E_LOCALE：语言对象缺 zh-CN、写了 zh-CN 和 en-US 以外的标签，报 E_LOCALE（i18n、ltext、按语言给的文件引用都一样）。"""
        self.bads([(drop('i18n', 'zh-CN'), 'E_LOCALE', 'i18n*'), (put('setup_questions', 1, 'question', 'fr-FR', 'Comment ?'), 'E_LOCALE', 'setup_questions[1].question*'),
                   (drop('members', 0, 'intro', 'zh-CN'), 'E_LOCALE', 'members[0].intro*'), (drop('triggers', 0, 'brief_file', 'zh-CN'), 'E_LOCALE', 'triggers[0].brief_file*'),
                   (put('members', 1, 'persona_file', 'ja-JP', 'members/worker.zh.md'), 'E_LOCALE', 'members[1].persona_file*'),
                   (put('webhook_sources', 0, 'why', 'zh-TW', '收推送'), 'E_LOCALE', 'webhook_sources[0].why*')])
        self.bads([(put('i18n', 'ja-JP', {'name': 'n', 'summary': 's', 'audience': 'a'}), 'E_LOCALE', 'i18n*')], base='tiny')

    # ================= 变量和条件（第 12 节，校验时能查的）=================
    def test_unknown_variable(self):
        """P-014、P-190、P-191、E_VAR_UNKNOWN：清单字符串和四类正文文件里的 {{键}} 没有来源（不是 vars 键、问题 key、project）报 E_VAR_UNKNOWN。"""
        self.bads([(put('members', 0, 'name', '{{nope}}负责人'), 'E_VAR_UNKNOWN', 'members[0].name'), (put('triggers', 0, 'title', '看 {{repos}}'), 'E_VAR_UNKNOWN', 'triggers[0].title'),
                   (put('healthcheck', 5, 'run', 'echo {{zz}}'), 'E_VAR_UNKNOWN', 'healthcheck[5].run'), (put('members', 0, 'permissions', 'mcp', ['{{ghost_mcp}}']), 'E_VAR_UNKNOWN', 'members[0].permissions.mcp*'),
                   (body('members/worker.zh.md', '我是 {{ghost_a}}'), 'E_VAR_UNKNOWN', 'members[1].persona_file*'), (body('briefs/daily.zh.md', '看 {{ghost_b}}'), 'E_VAR_UNKNOWN', 'triggers[0].brief_file*'),
                   (body('prompts/role.md', '角色 {{ghost_c}}'), 'E_VAR_UNKNOWN', 'prompts[1].file*'), (body('seed/notes.md', '笔记 {{ghost_d}}'), 'E_VAR_UNKNOWN', 'files[1].content_file*')], via='plan')

    def test_project_variable_needs_a_source(self):
        """P-061、E_VAR_UNKNOWN：没有 target 是 project.repo 的问题、也没有 project.repo，又用到 {{project}}，报 E_VAR_UNKNOWN。"""
        self.bads([(both(put('prompts', [{'key': 'goal', 'target': {'kind': 'project', 'project': '{{project}}'}, 'file': 'p.md'}]), body('p.md', '目标')),
                    'E_VAR_UNKNOWN', 'prompts[0].target.project')], base='tiny', via='plan', answers={})

    def test_secret_key_cannot_be_substituted(self):
        """P-060、P-192、P-194、E_VAR_SECRET：secret_file 问题的 key 写进 {{}}（清单字符串里、任务书正文里）报 E_VAR_SECRET。"""
        self.bads([(put('members', 0, 'goal', '密钥是 {{hook_secret}}'), 'E_VAR_SECRET', 'members[0].goal'),
                   (body('briefs/daily.zh.md', '带上 {{hook_secret}}'), 'E_VAR_SECRET', 'triggers[0].brief_file*')], via='plan')

    def test_bad_conditions(self):
        """P-057、P-097、P-125、P-145、P-153、P-168、P-173、P-179、P-201、P-202、P-211、E_COND：and、or、括号、<、contains、多余的词等写法，和键不是 vars 键或问题 key 的条件，
        报 E_COND，path 指到那个条件字段。"""
        self.bads([(put(*p, v), 'E_COND', s) for p, v, s in (
            (('members', 1, 'enabled_when'), 'extras and mode', 'members[1].enabled_when'), (('triggers', 3, 'enabled_when'), '(mode == lite)', 'triggers[3].enabled_when'),
            (('setup_questions', 6, 'when'), 'mode < 3', 'setup_questions[6].when'), (('prompts', 1, 'enabled_when'), 'tier contains go', 'prompts[1].enabled_when'),
            (('skills', 1, 'enabled_when'), 'ghost', 'skills[1].enabled_when'), (('files', 0, 'enabled_when'), 'ghost == 1', 'files[0].enabled_when'),
            (('healthcheck', 6, 'enabled_when'), 'extras or mode', 'healthcheck[6].enabled_when'), (('webhook_sources', 0, 'enabled_when'), 'mode == full lite', 'webhook_sources[0].enabled_when'),
            (('actions', 0, 'enabled_when'), 'not extras', 'actions[0].enabled_when'))])

    # ================= 交叉引用（第 15 节）=================
    def test_dangling_references(self):
        """P-096、P-111、P-114、P-161、P-162、P-212–P-216、P-231、P-234、P-235、E_REF：触发器的 member 和 source、project.lead、parent、skillhub:<名>、
        体检里的成员、触发器、skill 引用了包里没有的 key，各报一条 E_REF，path 指到写错的那个字段。"""
        self.bads([(put(*p, 'ghost' if p[-1] != 'workflow' else 'skillhub:ghost'), 'E_REF', s) for p, s in (
            (('triggers', 0, 'member'), 'triggers[0].member'), (('triggers', 1, 'source'), 'triggers[1].source'), (('project', 'lead'), 'project.lead'),
            (('members', 1, 'parent'), 'members[1].parent'), (('project', 'workflow'), 'project.workflow'), (('healthcheck', 0, 'key'), 'healthcheck[0].key'),
            (('healthcheck', 1, 'key'), 'healthcheck[1].key'), (('healthcheck', 2, 'expect', 'lead'), 'healthcheck[2].expect.lead'),
            (('healthcheck', 3, 'name'), 'healthcheck[3].name'), (('healthcheck', 4, 'expect', 'allowed_to_member'), 'healthcheck[4].expect.allowed_to_member'))])

    def test_project_lead_repo_must_match_project_repo(self):
        """P-231：project.lead 的成员仓库必须和 project.repo 归一后相同；不同报 E_REF。同一个仓库多一个结尾斜杠仍是同一个。"""
        other = self.tmp / 'other-repo'; other.mkdir()
        d = self.full(put('members', 0, 'repo', str(other)))
        self.assertIs(self.validate(d)['ok'], True, 'validate 不读答案，归一后的比较留给 plan（P-243）')
        self.bad1(d, 'E_REF', 'project.lead', via='plan', answers=self.ans())
        plan = self.good(self.full(put('members', 0, 'repo', '{{repo}}/')), self.ans())
        self.assertEqual(self.one(plan, 'project_set')['member'], 'lead')

    def test_secret_question_must_point_at_a_source(self):
        """P-059、P-290：secret_file 问题没写 target 报 E_MISSING_FIELD，target 写法不对报 E_VALUE，指到 webhook_sources 里没有的 key 报 E_REF。"""
        self.bad1(self.full(drop('setup_questions', 4, 'target')), 'E_MISSING_FIELD', 'setup_questions[4].target')
        self.bad1(self.full(put('setup_questions', 4, 'target', 'secret_file')), 'E_VALUE', 'setup_questions[4].target')
        self.bad1(self.full(put('setup_questions', 4, 'target', 'secret_file.ghost')), 'E_REF', 'setup_questions[4].target')

    def test_parent_cycle(self):
        """P-098：parent 引用成环（两个成员互为上级、自己是自己的上级）报错，path 落在某个成员的 parent 上。"""
        for muts in ((put('members', 0, 'parent', 'worker'),), (put('members', 1, 'parent', 'worker'),)):
            rec = self.validate(self.full(*muts))
            self.assertIs(rec['ok'], False, rec)
            self.assertTrue(any(re.fullmatch(r'members\[[01]\]\.parent', x['path']) for x in rec['errors']), self.pairs(rec))

    def test_duplicate_keys(self):
        """P-050、P-080、P-110、P-140、P-150、P-165、P-170、P-175、P-230、E_DUP：member、trigger、skill、webhook_source、prompt、action、file、问题的 key 在包里重复，各报一条 E_DUP。"""
        self.bads([(twin(k), 'E_DUP', k + '[*') for k in ('members', 'triggers', 'skills', 'webhook_sources', 'prompts', 'actions', 'files', 'setup_questions')])

    def test_unknown_agent_names(self):
        """P-071、P-072、P-163、P-233、P-291、E_AGENT：字面的智能体名字不在登记表里，校验时就报 E_AGENT，path 指到那个名字（prefer、fallback 的第几项、成员的 agent、accept_agent）。"""
        self.bads([(put('agent_policy', 'coding', 'prefer', 'gpt-zz'), 'E_AGENT', 'agent_policy.coding.prefer'),
                   (put('agent_policy', 'writing', 'fallback', ['claude', 'gemini-zz']), 'E_AGENT', 'agent_policy.writing.fallback[1]'),
                   (put('members', 0, 'agent', 'prefer', 'gpt-zz'), 'E_AGENT', 'members[0].agent.prefer'), (put('members', 1, 'agent', 'fallback', ['nobody-zz']), 'E_AGENT', 'members[1].agent.fallback[0]'),
                   (put('project', 'accept_agent', 'gpt-zz'), 'E_AGENT', 'project.accept_agent'),
                   (put('setup_questions', 5, 'default', 'gpt-zz'), 'E_AGENT', 'setup_questions[5].default')])

    def test_file_references(self):
        """P-005、P-151、P-172、P-232、P-288、E_FILE：文件引用指到不存在的文件、越出包（../、绝对路径）、目录、非文本文件、没有 SKILL.md 的 skill 目录，报 E_FILE，path 指到那条引用。"""
        self.bads([(put('members', 0, 'persona_file', 'members/ghost.md'), 'E_FILE', 'members[0].persona_file'), (put('triggers', 1, 'brief_file', '../x.md'), 'E_FILE', 'triggers[1].brief_file'),
                   (put('prompts', 0, 'file', '/etc/hostname'), 'E_FILE', 'prompts[0].file'), (put('files', 0, 'content_file', 'seed'), 'E_FILE', 'files[0].content_file'),
                   (put('actions', 0, 'file', 'actions/ghost.json'), 'E_FILE', 'actions[0].file'),
                   (both(put('skills', 1, 'source', 'skills/empty'), body('skills/empty/readme.md', '没有 SKILL.md')), 'E_FILE', 'skills[1].source'),
                   (put('triggers', 0, 'brief_file', 'en-US', 'briefs/ghost.md'), 'E_FILE', 'triggers[0].brief_file*'),
                   (both(put('members', 1, 'persona_file', 'zh-CN', 'members/bin.md'), body('members/bin.md', b'\x00\x01\xff\xfe' * 16)), 'E_FILE', 'members[1].persona_file*'),
                   (put('prompts', 1, 'file', '.git/x.md'), 'E_FILE', 'prompts[1].file'), (put('files', 1, 'content_file', ''), 'E_FILE', 'files[1].content_file')])

    def test_action_spec_file_limit(self):
        """P-172、P-289：动作规格文件超过 20 KB 报 E_FILE，path 指到 actions[0].file。"""
        big = json.dumps({'script': 'echo x', 'params': {}, 'danger': '', 'why': '只读' + 'x' * (21 * 1024)}, ensure_ascii=False)
        self.bads([(body('actions/ping.json', big), 'E_FILE', 'actions[0].file')])

    def test_trigger_key_length(self):
        """P-110、E_KEY_LEN：pack:<包id>:<触发器 key> 超过 64 字符报 E_KEY_LEN，path 指到触发器的 key。"""
        self.bads([(both(put('id', 'a' * 27), put('triggers', 0, 'key', 'k' * 32), put('healthcheck', 1, 'key', 'k' * 32)), 'E_KEY_LEN', 'triggers[0].key')])   # 5 + 27 + 1 + 32 = 65

    def test_features(self):
        """P-044、P-045、E_FEATURE：requires.features 里有词表外的词，校验就报 E_FEATURE；min_bot 比实例版本高，校验过、计划报 E_FEATURE。"""
        self.bads([(put('requires', 'features', ['skillhub/v1', 'time-travel']), 'E_FEATURE', 'requires.features*')])
        d = self.full(put('requires', 'min_bot', '99.0.0'))
        self.assertIs(self.validate(d)['ok'], True)
        self.bad1(d, 'E_FEATURE', 'requires*', via='plan', answers=self.ans())

    def test_question_shape_rules(self):
        """P-053、P-054：choice 的 option value 重复、default 的类型和问题的 type 不一致，报错，path 落在那个问题里。"""
        self.bads([(push('setup_questions', 2, 'options', {'value': 'lite', 'label': L('又一个精简')}), ('E_DUP', 'E_VALUE'), 'setup_questions[2].options*'),
                   (put('setup_questions', 3, 'default', 'yes'), ('E_TYPE', 'E_VALUE'), 'setup_questions[3].default')])


class Plan(PackBase):
    # ================= 计划的形状和步骤（第 17 节）=================
    def test_plan_shape_and_answers_echo(self):
        """P-250、P-193、P-194、P-271：成功回执是 ok 和 plan；plan 正好七个字段；answers 回显可见问题的答案（给了的用给的，没给的用 default），secret_file 只显示“已提供”；
        步骤的 op 都在词表里；这个全套包引入的十三类 needs_approval 都有，ref 带目标、命令原文、哈希或具体权限值；回执是键排好序、紧凑分隔、不转义中文的一行。"""
        d = self.full()
        plan = self.good(d, self.ans(nick='阿福'))
        rec = json.loads(self.raw)
        self.assertEqual(set(rec), {'ok', 'plan'})
        self.assert_plan_shape(plan)
        self.assertEqual((plan['id'], plan['version']), (PID, '1.2.3'))
        self.assertEqual(plan['answers'], {'repo': self.repo, 'nick': '阿福', 'mode': 'full', 'extras': True, 'hook_secret': '已提供', 'runner': 'claude', 'deep': '深'})
        self.assertEqual({n['kind'] for n in plan['needs_approval']}, APPROVAL_KINDS)

        def refs(kind): return json.dumps([n['ref'] for n in plan['needs_approval'] if n['kind'] == kind], ensure_ascii=False, sort_keys=True)
        for kind in ('skill_content', 'file_seed', 'prompt_write', 'persona_content', 'trigger_brief'):
            self.assertIn('sha256:', refs(kind), kind)
        self.assertIn('wf-skill', refs('skill_content'))
        self.assertIn('ACC_RULES.md', refs('file_seed'))
        self.assertIn('proj', refs('prompt_write'))
        self.assertIn('lead', refs('persona_content'))
        self.assertIn('acc-ping', refs('action_register'))
        self.assertIn('/opt/acc-data', refs('member_permission'))
        self.assertIn('claude', refs('agent_choice'))
        self.assertIn('skillhub:wf-skill', refs('project_workflow'))
        self.assertIn('github', refs('webhook_source'))
        self.assertIn('status --short', refs('trigger_command'))
        self.assertIn('service', refs('run_policy'))
        self.assertIn('daily', refs('trigger_brief'))
        self.assertIn('rev-parse --is-inside-work-tree', refs('healthcheck_command'))
        self.assertEqual(self.raw.strip('\n'), json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(',', ':')), 'P-271 的序列化')
        self.assertEqual(self.good(self.tiny(), {})['needs_approval'], [], '什么都不建的包没有要批的')

    def test_every_op_in_fixed_order(self):
        """P-015、P-260：清单顶层字段倒着写，步骤照样按 17.3 的固定顺序：skill_register、skill_mount、file_seed、prompt_write、action_register、member_upsert、project_set、
        hook_add、trigger_upsert、healthcheck_run（词表里十种 op 都出现）；同一种里按声明顺序；healthcheck_run 只有一项、排最后，items 按声明顺序。"""
        m, f = full_pack()
        plan = self.good(self.mk(dict(reversed(list(m.items()))), f))
        self.assertEqual([s['op'] for s in plan['steps']], FULL_OPS)
        self.assertEqual(set(FULL_OPS), set(OPS), '夹具：十种 op 都在')
        self.assertEqual([a['name'] for a in self.args_of(plan, 'skill_register')], ['wf-skill', 'helper-skill'])
        self.assertEqual([a['path'] for a in self.args_of(plan, 'file_seed')], ['ACC_RULES.md', 'docs/ACC_NOTES.md'])
        self.assertEqual([a['name'] for a in self.args_of(plan, 'member_upsert')], ['小助负责人', '小助执行'])
        self.assertEqual([a['key'] for a in self.args_of(plan, 'trigger_upsert')], [f'pack:{PID}:daily', f'pack:{PID}:on-push', f'pack:{PID}:worker-tick'])
        items = self.one(plan, 'healthcheck_run')['items']
        self.assertEqual([i['type'] for i in items], ['member', 'trigger', 'project', 'skill', 'mcp', 'command', 'member'])

    def test_steps_for_skills_files_prompts_actions(self):
        """P-061、P-152、P-155、P-167、P-172、P-177、P-178、P-191、P-192、P-252：skill_register 带 name 和 source，只有 mount 为真的出 skill_mount（项目是推导出的短名）；
        file_seed 带项目、路径、替换后的正文、if_missing（默认真）；prompt_write 带目标和替换后的正文；action_register 带动作名和规格，规格里的 {{}} 原样不替换。"""
        plan = self.good(self.full())
        reg = self.args_of(plan, 'skill_register')
        self.assertEqual([a['name'] for a in reg], ['wf-skill', 'helper-skill'])
        for a in reg: self.assertIn('skills/' + a['name'], str(a['source']))
        self.assertEqual([(a['name'], a['project']) for a in self.args_of(plan, 'skill_mount')], [('helper-skill', 'proj')])
        rules, notes = self.one(plan, 'file_seed', path='ACC_RULES.md'), self.one(plan, 'file_seed', path='docs/ACC_NOTES.md')
        self.assertEqual((rules['project'], rules['content'].strip(), rules['if_missing']), ('proj', 'SEED-RULES 小助 proj', True))
        self.assertEqual((notes['project'], notes['content'].strip(), notes['if_missing']), ('proj', 'SEED-NOTES', False))
        pw = self.args_of(plan, 'prompt_write')
        self.assertEqual([a['content'].strip() for a in pw], ['GOAL-PROMPT 你好-VAR proj', 'ROLE-PROMPT'])
        self.assertIn('proj', json.dumps(pw[0]['target'], ensure_ascii=False)); self.assertIn('评审', json.dumps(pw[1]['target'], ensure_ascii=False))
        act = self.one(plan, 'action_register', name='acc-ping')
        self.assertIn('PING-{{nick}}-{{not_a_var}}', json.dumps(act['spec'], ensure_ascii=False), '动作规格不做替换')

    def test_steps_for_members(self):
        """P-007、P-012、P-081–P-105、P-099、P-191、P-252、P-254、P-255：member_upsert 带替换后的名字、仓库、线、目标、投递目标、权限各项和 token；persona 是 persona_file
        替换后的正文后面接 never 折成的“不做”一节；实例语言是中文时按语言给的文件取 zh-CN；agent、model、effort 是选用的最终结果。"""
        plan = self.good(self.full())
        a = self.one(plan, 'member_upsert', name='小助负责人')
        self.assertEqual(a['key'], 'lead', 'member_upsert.args.key 写包内 member key（P-294）')
        want = {'repo': self.repo, 'line': '小助主线', 'kind': '常驻', 'goal': '照看 你好-VAR', 'title': '负责人', 'session': '接着', 'to': '主人', 'template': '执行',
                'parent': '主人', 'read': ['/opt/acc-data'], 'tools': ['Read', 'Grep'], 'mcp': ['你好-VAR-mcp'], 'actions': ['acc-ping'],
                'token': {'warm_min': 30, 'cache_ttl': '1h', 'warm_compact': True}, 'agent': 'claude', 'model': 'sonnet', 'effort': 'medium'}
        self.assertEqual({k: a.get(k) for k in want}, want)
        for k, word in (('intro', 'INTRO-LEAD'), ('objective', 'OBJ-LEAD'), ('why', 'WHY-LEAD')): self.assertIn(word, json.dumps(a[k], ensure_ascii=False), k)
        p = a['persona']
        self.assertIn('LEAD-PERSONA 我是小助，在 proj 干活。你好-VAR', p)
        self.assertIn('不做', p)
        self.assertLess(p.index('LEAD-PERSONA'), p.index('NEVER-A 不合并')); self.assertLess(p.index('NEVER-A 不合并'), p.index('NEVER-B 不发版'))
        w = self.one(plan, 'member_upsert', name='小助执行')
        self.assertEqual((w['key'], w['parent']), ('worker', 'lead'), 'key 和 parent 都写包内 member key（P-294、P-298）')
        self.assertEqual((w['session'], w['to'], w['tools']), ('新开', '成员 小助负责人', ['Read']))
        self.assertIn('WORKER-ZH 小助', w['persona']); self.assertNotIn('WORKER-EN', w['persona'])
        self.assertNotIn('{{', json.dumps([a, w], ensure_ascii=False), '成员步骤里不该还有没替换的占位符')

    def test_steps_for_project_hook_triggers_healthcheck(self):
        """P-113–P-123、P-133、P-134、P-146、P-160–P-163、P-219、P-251、P-252、P-253：project_set 带项目短名、主负责人、workflow、accept_agent；hook_add 带来源名、kind、rate、
        why 和 secret_question（问题的 key）；trigger_upsert 的 key 是 pack:<包id>:<键>，带类型、when 或 source/match、替换后的名字和任务书正文，policy 是触发器的逐字段盖在顶层上
        （quiet 整体换），没写 policy 的用顶层的；healthcheck_run 的 items 里命令和名字替换过。"""
        plan = self.good(self.full())
        ps = self.one(plan, 'project_set')
        self.assertEqual((ps['project'], ps['repo'], ps['member'], ps['workflow'], ps['accept_agent']), ('proj', self.repo, 'lead', 'skillhub:wf-skill', 'claude'),
                         'project_set 带 repo，member 写包内 key，workflow 写替换后的原值（P-294、P-295、P-298）')
        h = self.one(plan, 'hook_add')
        self.assertEqual((h['name'], h['kind'], h['rate'], h['secret_question']), ('gh', 'github', 30, 'hook_secret'))
        self.assertIn('WHY-HOOK', json.dumps(h['why'], ensure_ascii=False))
        daily = self.one(plan, 'trigger_upsert', key=f'pack:{PID}:daily')
        self.assertEqual((daily['type'], daily['when'], daily['name'], daily['title'], daily['session'], daily['to']), ('schedule', 'cron 0 9 * * *', '小助·日报', '每天的日报', '新开', '主人'))
        self.assertEqual(daily['member'], 'lead', 'trigger_upsert.args.member 写包内 member key（P-294）')
        self.assertEqual((daily['verify'], daily['probe'], daily['probe_every']), (f'test -d {self.repo}', f'git -C {self.repo} status --short', '10 分钟'))
        self.assertIn(f'BRIEF-ZH 看 {self.repo} 的 full', daily['brief']); self.assertNotIn('BRIEF-EN', daily['brief'])
        self.assertEqual(daily['policy'], {'budget_usd': 5, 'dedupe': 'service', 'quiet': {'if_exactly': '安静B', 'then': 'record_only'}})
        push_ = self.one(plan, 'trigger_upsert', key=f'pack:{PID}:on-push')
        self.assertEqual((push_['type'], push_['source'], push_['match']), ('webhook', 'gh', 'push'))
        self.assertIn('PUSH-BRIEF 小助', push_['brief'])
        self.assertEqual(push_['policy'], {'budget_usd': 3, 'dedupe': 'service', 'quiet': {'if_exactly': '安静A', 'then': 'record_only'}})
        tick = self.one(plan, 'trigger_upsert', key=f'pack:{PID}:worker-tick')
        self.assertEqual((tick['when'], tick['member']), ('每 2 小时', 'worker'))
        items = self.one(plan, 'healthcheck_run')['items']
        self.assertEqual(items[5]['run'], f'git -C {self.repo} rev-parse --is-inside-work-tree')
        self.assertEqual((items[4]['name'], items[3]['name']), ('你好-VAR-mcp', 'helper-skill'))

    def test_defaults_are_filled_in(self):
        """P-082、P-091、P-118、P-141、P-142、P-143、P-178：没写的字段按规范的默认值进计划：来源名等于 key、kind 是 hmac、rate 是 60；成员模板是“执行”、session 是“接着”；
        种子文件 if_missing 为真；webhook 触发器可以不写任务书。"""
        def small(m, f):
            m['setup_questions'] = [{'key': 'repo', 'type': 'path', 'target': 'project.repo', 'question': L('仓库？')},
                                    {'key': 'sec', 'type': 'secret_file', 'required': False, 'target': 'secret_file.inbox', 'question': L('密钥？')}]
            m['members'] = [{'key': 'solo', 'name': '独行', 'repo': '{{repo}}', 'intro': L('介绍'), 'objective': L('目标')}]
            m['webhook_sources'] = [{'key': 'inbox', 'why': L('收事件')}]
            m['triggers'] = [{'key': 'on-event', 'member': 'solo', 'type': 'webhook', 'source': 'inbox'}]
            m['files'] = [{'key': 'seed', 'path': 'SEED.md', 'content_file': 'seed.md'}]; f['seed.md'] = '种子'
        plan = self.good(self.tiny(small), {'repo': self.repo, 'sec': str(self.secret)})
        h = self.one(plan, 'hook_add')
        self.assertEqual((h['name'], h['kind'], h['rate'], h['secret_question']), ('inbox', 'hmac', 60, 'sec'))
        mem = self.one(plan, 'member_upsert', name='独行')
        self.assertEqual((mem['template'], mem['session'], mem['repo'], mem['parent']), ('执行', '接着', self.repo, '主人'), 'parent 没写时写清楚默认上级（P-298）')
        self.assertIs(self.one(plan, 'file_seed', path='SEED.md')['if_missing'], True)
        self.assertEqual(self.one(plan, 'trigger_upsert')['key'], f'pack:{PID}:on-event')
        self.assertEqual(plan['agents'], {}, '没写 agent 的成员不进 agents 一节')

    def test_project_without_members_is_legal(self):
        """P-298、P-295：只有 project 没有成员的包合法；project_set 不带 member，带项目短名和 repo；包没写 workflow 时步骤里也没有 workflow。"""
        def small(m, f):
            m['setup_questions'] = [{'key': 'repo', 'type': 'path', 'target': 'project.repo', 'question': L('仓库？')}]
            m['project'] = {'repo': '{{repo}}'}
        plan = self.good(self.tiny(small), {'repo': self.repo})
        ps = self.one(plan, 'project_set')
        self.assertEqual((ps['project'], ps['repo']), ('proj', self.repo))
        self.assertNotIn('member', ps); self.assertNotIn('workflow', ps)
        self.assertEqual(self.args_of(plan, 'member_upsert'), [])

    def test_secret_never_appears_in_receipt(self):
        """P-060、P-194、P-253：secret_file 答案的明文（路径和文件内容）不出现在整个回执里，成功和失败都一样；hook_add 只写问题的 key；没答的显示“未提供”。"""
        d = self.full()
        plan = self.good(d)
        for word in ('SECRETPATHZZ', 'SECRETBODYZZ', str(self.secret)): self.assertNotIn(word, self.raw)
        self.assertEqual(plan['answers']['hook_secret'], '已提供')
        self.assertEqual(self.one(plan, 'hook_add')['secret_question'], 'hook_secret')
        self.bad1(d, 'E_ANSWER_UNKNOWN', 'answers.proxy', via='plan', answers=self.ans(proxy='x'))
        for word in ('SECRETPATHZZ', 'SECRETBODYZZ'): self.assertNotIn(word, self.raw)
        plan = self.good(d, {'repo': self.repo})
        self.assertEqual(plan['answers']['hook_secret'], '未提供')

    # ================= 条件和裁剪 =================
    def test_enabled_when_prunes_steps(self):
        """P-097、P-125、P-153、P-168、P-179、P-203、P-211、P-261：enabled_when 为假的成员、触发器、skill、提示词、种子文件、体检项不进计划；
        when 为假的问题不出现在 answers 里，按没有答案算。"""
        def remove_worker_refs(m, f):
            m['triggers'] = [t for t in m['triggers'] if t['member'] != 'worker']
            m['healthcheck'] = [h for h in m['healthcheck'] if not (h['type'] == 'member' and h.get('key') == 'worker')]
        d = self.full(put('skills', 1, 'enabled_when', 'extras'), put('files', 0, 'enabled_when', 'mode != lite'), put('prompts', 0, 'enabled_when', 'deep'),
                      put('healthcheck', 3, 'enabled_when', 'extras'), remove_worker_refs)
        plan = self.good(d, self.ans(extras=False, mode='lite'))
        self.assertEqual([a['name'] for a in self.args_of(plan, 'member_upsert')], ['小助负责人'])
        self.assertEqual([a['key'] for a in self.args_of(plan, 'trigger_upsert')], [f'pack:{PID}:daily', f'pack:{PID}:on-push', f'pack:{PID}:lite-only'])
        self.assertEqual([a['name'] for a in self.args_of(plan, 'skill_register')], ['wf-skill']); self.assertEqual(self.args_of(plan, 'skill_mount'), [])
        self.assertEqual([a['path'] for a in self.args_of(plan, 'file_seed')], ['docs/ACC_NOTES.md'])
        self.assertEqual([a['content'].strip() for a in self.args_of(plan, 'prompt_write')], ['ROLE-PROMPT'])
        self.assertEqual([i['type'] for i in self.one(plan, 'healthcheck_run')['items']], ['member', 'trigger', 'project', 'mcp', 'command'])
        self.assertNotIn('member:worker', plan['agents']); self.assertIn('member:lead', plan['agents'])
        self.assertNotIn('deep', plan['answers']); self.assertEqual(plan['answers']['extras'], False)

    def test_reference_to_pruned_object_is_ref_error(self):
        """P-231、P-234、P-235、P-261：引用被 enabled_when 裁掉的成员、skill、webhook source 不悄悄跳过引用方，计划报 E_REF；
        validate 不读答案，conditional 裁剪留在 plan（P-243）。"""
        def refs(m, f):
            m['skills'][1]['enabled_when'] = 'extras'
            m['webhook_sources'][0]['enabled_when'] = 'mode == full'
            m['project']['lead'] = 'worker'
            m['healthcheck'][6].pop('enabled_when', None)   # 引用方自己不裁掉，才能测“引用了被裁掉的对象”
            child = copy.deepcopy(m['members'][1]); child['key'] = 'child'; child['name'] = '{{nick}}协作'; child['parent'] = 'worker'; child.pop('enabled_when', None)
            m['members'].append(child)
        d = self.full(refs)
        self.assertIs(self.validate(d)['ok'], True)
        rec = self.call('plan', d, answers=self.ans(extras=False, mode='lite'))
        self.assertIs(rec['ok'], False, rec)
        for path in ('triggers[2].member', 'healthcheck[6].key', 'project.lead', 'members[2].parent', 'healthcheck[3].name', 'triggers[1].source'):
            self.assertTrue(self.hit(rec, 'E_REF', path), f'{path} 应当报 E_REF。实际报的：{self.pairs(rec)}')

    def test_condition_semantics(self):
        """P-055、P-200、P-202、P-203：三种条件写法的真假：键（布尔真、非空串为真）、键 == 值（裸词或双引号串）、键 != 值（键没答案也算不等）；键可以是 vars 键；
        when 为假的问题哪怕有 default 也按没答案算。"""
        conds = {'c01': 'flag', 'c02': 'word', 'c03': 'word == "hello world"', 'c04': 'word != hello', 'c05': 'kind == a', 'c06': 'kind != a', 'c07': 'hidden != x',
                 'c08': 'hidden', 'c09': 'v', 'c10': 'v == gold', 'c11': 'hidden == x', 'c12': 'v != gold', 'c13': 'opt', 'c14': 'opt != z'}
        def small(m, f):
            m['vars'] = {'v': 'gold'}
            m['setup_questions'] = [
                {'key': 'repo', 'type': 'path', 'target': 'project.repo', 'question': L('仓库？')}, {'key': 'flag', 'type': 'boolean', 'default': False, 'question': L('开吗？')},
                {'key': 'word', 'type': 'string', 'default': 'hello world', 'question': L('词？')},
                {'key': 'kind', 'type': 'choice', 'default': 'a', 'options': [{'value': 'a', 'label': L('甲')}, {'value': 'b', 'label': L('乙')}], 'question': L('哪种？')},
                {'key': 'hidden', 'type': 'string', 'default': 'x', 'when': 'flag', 'question': L('开了才问')},
                {'key': 'opt', 'type': 'string', 'required': False, 'question': L('可不答')}]
            m['project'] = {'repo': '{{repo}}'}
            m['files'] = [{'key': k, 'path': k + '.md', 'content_file': 'seed.md', 'enabled_when': c} for k, c in conds.items()]; f['seed.md'] = '种子'
        d = self.tiny(small)
        def on(answers):
            plan = self.good(d, dict({'repo': self.repo}, **answers))
            return [a['path'][:-3] for a in self.args_of(plan, 'file_seed')], plan
        got, plan = on({})
        self.assertEqual(got, ['c02', 'c03', 'c04', 'c05', 'c07', 'c09', 'c10', 'c14'])
        self.assertEqual({k: plan['answers'].get(k) for k in ('repo', 'flag', 'word', 'kind')}, {'repo': self.repo, 'flag': False, 'word': 'hello world', 'kind': 'a'})
        self.assertNotIn('hidden', plan['answers'], '不可见的问题不回显')
        self.assertNotIn('opt', plan['answers'], '可见、非必填、没答、无默认的问题不回显（P-297）')
        got, plan = on({'flag': True, 'kind': 'b', 'word': 'hello', 'opt': 'z'})
        self.assertEqual(got, ['c01', 'c02', 'c06', 'c08', 'c09', 'c10', 'c11', 'c13'])
        self.assertEqual(plan['answers']['hidden'], 'x')

    # ================= 答案 =================
    def test_answers_override_defaults_and_substitution_is_single_pass(self):
        """P-190、P-193、P-195：给了的答案盖过 default；vars、答案、{{project}} 都替换进清单字符串和正文；替换是纯文本、只扫一遍，答案里的 {{repo}} 原样留着。"""
        plan = self.good(self.full(), self.ans(nick='阿{{repo}}', mode='lite'))
        self.assertEqual(plan['answers']['nick'], '阿{{repo}}')
        a = self.one(plan, 'member_upsert', name='阿{{repo}}负责人')
        self.assertIn('LEAD-PERSONA 我是阿{{repo}}，在 proj 干活。你好-VAR', a['persona'])
        self.assertEqual(a['line'], '阿{{repo}}主线')
        self.assertIn(f'BRIEF-ZH 看 {self.repo} 的 lite', self.one(plan, 'trigger_upsert', key=f'pack:{PID}:daily')['brief'])

    def test_answers_from_stdin(self):
        """开头“不写 --answers-file 就从标准输入读 JSON；两者都没有就全用默认值”、P-270：答案走标准输入和走文件，回执逐字节相同；都不给时必填的没答案，报 E_ANSWER_MISSING。"""
        d = self.full()
        self.good(d, self.ans(nick='阿福')); a = self.raw
        self.good(d, None, stdin=json.dumps(self.ans(nick='阿福'), ensure_ascii=False)); b = self.raw
        self.assertEqual(a, b)
        self.bad1(d, 'E_ANSWER_MISSING', 'answers.repo', via='plan')

    def test_missing_required_answer(self):
        """P-055、P-193、P-280、P-281、E_ANSWER_MISSING：required（默认真）又没有 default 的问题没答，计划失败，path 是 answers.<键>，不出部分计划；validate 照过（P-243）。"""
        d = self.full()
        self.assertIs(self.validate(d)['ok'], True)
        rec = self.bad1(d, 'E_ANSWER_MISSING', 'answers.repo', via='plan', answers={'nick': '阿福'})
        self.assertEqual(set(rec), {'ok', 'errors'})

    def test_unknown_answer_key(self):
        """P-197、E_ANSWER_UNKNOWN：答案里有包没声明的键，报 E_ANSWER_UNKNOWN，path 是 answers.<键>。"""
        self.bad1(self.full(), 'E_ANSWER_UNKNOWN', 'answers.proxy', via='plan', answers=self.ans(proxy='http://127.0.0.1:1'))

    def test_answer_types(self):
        """P-196、E_ANSWER_TYPE：答案的类型或取值和问题的 type 对不上（布尔答成字符串、choice 答了选项外的值、字符串答成数字、secret_file 不是绝对路径、agent 答成数字），
        各报一条 E_ANSWER_TYPE，path 是 answers.<键>。"""
        d = self.full()
        rec = self.call('plan', d, answers=self.ans(extras='yes', mode='nope', nick=5, hook_secret='relative/hook.key', runner=7))
        self.assertIs(rec['ok'], False, rec)
        for k in ('extras', 'mode', 'nick', 'hook_secret', 'runner'): self.assertIn(('E_ANSWER_TYPE', 'answers.' + k), self.pairs(rec))
        self.bad1(d, 'E_ANSWER_TYPE', 'answers.repo', via='plan', answers=self.ans(repo=True))

    def test_answers_must_be_a_strict_json_object(self):
        """P-198、E_ANSWERS：答案输入是数组、不是 JSON、有重复键、有 NaN，报 E_ANSWERS（走文件和走标准输入都一样）。"""
        d = self.full(); good = json.dumps(self.ans(), ensure_ascii=False)
        for name, text in (('数组', '[' + good + ']'), ('不是 JSON', '{repo: 1'), ('重复键', good[:-1] + ', "nick": "a", "nick": "b"}'), ('NaN', good[:-1] + ', "nick": NaN}'), ('字符串', '"x"')):
            with self.subTest(case=name):
                self.bad1(d, 'E_ANSWERS', via='plan', answers=text)
        self.bad1(d, 'E_ANSWERS', via='plan', stdin='[1, 2]')

    def test_answers_input_is_limited_to_64kb(self):
        """P-300、P-285、E_ANSWERS：答案输入的原始字节正好 64 KB 可以解析；多一个字节，走文件和走标准输入都在解析前报 E_ANSWERS，path 是 answers。"""
        d = self.full()
        base = json.dumps(self.ans(), ensure_ascii=False)
        pad = 64 * 1024 - len(base.encode('utf-8'))
        self.assertGreaterEqual(pad, 0, '夹具：答案原文应当能垫到 64 KB')
        exact = base + ' ' * pad
        self.assertEqual(len(exact.encode('utf-8')), 64 * 1024)
        self.good(d, exact)
        over = exact + ' '
        self.bad1(d, 'E_ANSWERS', 'answers', via='plan', answers=over)
        self.bad1(d, 'E_ANSWERS', 'answers', via='plan', stdin=over)

    def test_each_substituted_string_is_limited_to_256kb(self):
        """P-301、E_LIMIT：一次替换生成的字符串正好 256 KB 可以；多一个字节报 E_LIMIT，path 落在引用该正文的字段。"""
        def big(m, f):
            m['setup_questions'].append({'key': 'big', 'type': 'string', 'required': False, 'question': L('大文本？')})
            f['briefs/push.md'] = '{{big}}' * 256
        d = self.full(big)
        plan = self.good(d, self.ans(big='x' * 1024))
        brief = self.one(plan, 'trigger_upsert', key=f'pack:{PID}:on-push')['brief']
        self.assertEqual(len(brief.encode('utf-8')), 256 * 1024)
        self.bad1(d, 'E_LIMIT', None, via='plan', answers=self.ans(big='x' * 1025))

    def test_whole_plan_is_limited_to_2mb(self):
        """P-302、P-280、E_LIMIT：整份计划（不含 digest）规范化序列化后超过 2 MB 报 E_LIMIT，不产生部分计划；validate 不受这条计划上限影响。"""
        def many(m, f):
            m['setup_questions'] = [{'key': 'repo', 'type': 'path', 'target': 'project.repo', 'question': L('仓库？')}]
            m['project'] = {'repo': '{{repo}}'}
            m['files'] = [{'key': f'seed{i}', 'path': f'seed{i}.md', 'content_file': f'seed/{i}.md'} for i in range(10)]
            for i in range(10): f[f'seed/{i}.md'] = 'x' * 210_000
        d = self.tiny(many)
        self.assertIs(self.validate(d)['ok'], True)
        self.bad1(d, 'E_LIMIT', None, via='plan', answers={'repo': self.repo})

    def test_substituted_values_are_checked(self):
        """P-081：成员名字替换后超过 20 字符，计划报 E_VALUE，path 指到这个成员的 name。"""
        self.bad1(self.full(), 'E_VALUE', 'members[0].name', via='plan', answers=self.ans(nick='很' * 18))

    def test_plan_values_use_target_command_validation(self):
        """P-299：替换后会成为服务命令参数的值，按目标命令自己的规则校验：成员名、触发器 when、probe_every、事件来源名、投递目标、prompt 目标。
        不合法时值报错，path 指到计划里写出这个值的清单字段。"""
        def vals(m, f):
            for key, label in (('sched', '什么时候跑？'), ('probe_dur', '多久探一次？'), ('source_name', '来源叫什么？'), ('deliver_to', '结果发给谁？'), ('role_name', '写到哪个角色？')):
                m['setup_questions'].append({'key': key, 'type': 'string', 'required': False, 'question': L(label)})
            m['triggers'][0]['when'] = '{{sched}}'
            m['triggers'][0]['probe_every'] = '{{probe_dur}}'
            m['webhook_sources'][0]['name'] = '{{source_name}}'
            m['members'][0]['permissions']['to'] = '{{deliver_to}}'
            m['prompts'][1]['target']['name'] = '{{role_name}}'
        d = self.full(vals)
        answers = self.ans(nick='--坏', sched='cron 61 9 * * *', probe_dur='--help', source_name='--bad', deliver_to='--help', role_name='--bad')
        rec = self.call('plan', d, answers=answers)
        self.assertIs(rec['ok'], False, rec)
        for path in ('members[0].name', 'triggers[0].when', 'triggers[0].probe_every', 'webhook_sources[0].name', 'members[0].permissions.to', 'prompts[1].target.name'):
            self.assertTrue(self.hit(rec, 'E_VALUE', path), f'{path} 应当报 E_VALUE。实际报的：{self.pairs(rec)}')

    def test_command_argument_injection_characters_are_rejected(self):
        """P-299：替换后会成为服务命令参数的值，以 -- 开头、含换行、控制字符、零宽或双向格式字符，一律拒绝。这里用成员名逐个盖住这几类。"""
        d = self.full()
        bad = {'dash': '--坏', 'newline': '坏\n蛋', 'control': '坏\x01蛋', 'zero_width': '坏\u200b蛋', 'bidi': '坏\u202e蛋'}
        for name, nick in bad.items():
            with self.subTest(case=name):
                self.bad1(d, 'E_VALUE', 'members[0].name', via='plan', answers=self.ans(nick=nick))

    # ================= 智能体选用 =================
    def test_agents_section_when_prefer_usable(self):
        """P-073、P-074、P-077、P-250、P-255：agents 一节的键是 agent_policy 的用途名加每个带 agent 的成员（member:<key>）；prefer 能用就选它，fell_back 为假，
        model、effort 是选中那家的那一条，prefer、fallback 回显（变量已替换）；别名（antigravity）回执写正式名 agy；member_upsert 写的是选用的最终结果。"""
        self.ready()
        plan = self.good(self.full(put('agent_policy', 'coding', 'fallback', ['antigravity', 'claude'])), self.ans(runner='antigravity'))
        ag = plan['agents']
        self.assertEqual(set(ag), {'coding', 'writing', 'member:lead', 'member:worker'})
        c = ag['coding']
        self.assertEqual((c['agent'], c['model'], c['effort'], c['recommended'], c['fell_back'], c['prefer']), ('devin', FREE2, 'high', 'devin', False, 'devin'))
        self.assertEqual([(t['name'], t['status']) for t in c['tried']], [('devin', 'ok')])
        self.assertEqual(len(c['fallback']), 2); self.assertEqual(c['fallback'][1], 'claude')
        self.assertEqual((ag['writing']['agent'], ag['writing']['recommended'], ag['writing']['fell_back'], ag['writing']['fallback']), ('agy', 'agy', False, []))
        self.assertEqual((ag['member:lead']['agent'], ag['member:lead']['model'], ag['member:lead']['effort']), ('claude', 'sonnet', 'medium'))
        w = self.one(plan, 'member_upsert', name='小助执行')
        self.assertEqual((w['agent'], w['model'], w['effort']), ('devin', FREE2, 'high'))
        self.assertEqual((ag['member:worker']['agent'], ag['member:worker']['model'], ag['member:worker']['effort']), ('devin', FREE2, 'high'))

    def test_agents_fall_back_when_prefer_unavailable(self):
        """P-072、P-073、P-250、P-255：prefer（devin）不可用时按 fallback 顺序退到第一家能用的：fell_back 为真，recommended 还是 prefer，tried 按尝试顺序记下两家，
        model、effort 换成退到的那家的那一条；member_upsert 写的是退到的那家。"""
        self.ready(); self.devin_down()
        plan = self.good(self.full())
        for k in ('coding', 'member:worker'):
            c = plan['agents'][k]
            self.assertEqual((c['agent'], c['model'], c['effort'], c['recommended'], c['fell_back']), ('claude', 'sonnet', 'low', 'devin', True), k)
            self.assertEqual([(t['name'], t['status']) for t in c['tried']], [('devin', 'not_logged_in'), ('claude', 'ok')], k)
            self.assertEqual((c['prefer'], c['fallback']), ('devin', ['claude']), k)
        self.assertIs(plan['agents']['member:lead']['fell_back'], False)
        w = self.one(plan, 'member_upsert', name='小助执行')
        self.assertEqual((w['agent'], w['model'], w['effort']), ('claude', 'sonnet', 'low'))

    def test_all_candidates_unavailable(self):
        """P-243、P-280、P-281、E_AGENT_UNAVAILABLE：prefer 加 fallback 全不可用（都是登记表里有、实例没配的），validate 照过，计划失败：用途的 path 是 agents.<用途>，
        成员的落在 agents. 下、带成员 key；不出部分计划。"""
        d = self.full(put('agent_policy', 'coding', {'prefer': 'zcode', 'fallback': ['pi']}), put('members', 1, 'agent', {'prefer': 'pi', 'fallback': ['zcode']}))
        self.assertIs(self.validate(d)['ok'], True)
        rec = self.bad1(d, 'E_AGENT_UNAVAILABLE', 'agents.coding', via='plan', answers=self.ans())
        self.assertTrue(any(x['code'] == 'E_AGENT_UNAVAILABLE' and x['path'].startswith('agents.') and 'worker' in x['path'] for x in rec['errors']), self.pairs(rec))
        self.assertEqual(set(rec), {'ok', 'errors'})

    def test_unknown_agent_from_answer_fails_plan(self):
        """P-071、P-077、P-291：prefer 里是变量时留到计划时查；agent 问题的答案填了登记表里没有的名字，计划报 E_ANSWER_TYPE，validate 照过。"""
        d = self.full()
        rec = self.call('plan', d, answers=self.ans(runner='gpt-zz'))
        self.assertIs(rec['ok'], False, rec)
        self.assertTrue(self.hit(rec, 'E_ANSWER_TYPE', 'answers.runner'), self.pairs(rec))

    def test_agent_policy_and_uninstall_make_no_steps(self):
        """P-076、P-180、P-219：agent_policy 只产生 agents 一节，uninstall 只校验形状，都不产生步骤：只写了这两节的包，计划里没有任何建东西的步骤。"""
        d = self.tiny(put('agent_policy', {'coding': {'prefer': 'claude', 'fallback': []}}), put('uninstall', {'mode': 'disable', 'members': 'keep', 'keep': ['skillhub']}))
        plan = self.good(d, {})
        self.assert_plan_shape(plan)
        self.assertEqual(set(plan['agents']), {'coding'}); self.assertEqual(plan['agents']['coding']['agent'], 'claude')
        self.assertEqual(plan['steps'], [], '没写 healthcheck 时也没有 healthcheck_run（P-296）')

    def test_no_healthcheck_step_when_all_items_are_pruned(self):
        """P-296、P-261：healthcheck 写了项目但裁剪后一项都不剩，不出 healthcheck_run 步骤。"""
        def small(m, f):
            m['setup_questions'] = [{'key': 'flag', 'type': 'boolean', 'default': False, 'question': L('开吗？')}]
            m['healthcheck'] = [{'type': 'command', 'run': 'true', 'expect': {'exit': 0}, 'enabled_when': 'flag'}]
        plan = self.good(self.tiny(small), {})
        self.assertEqual(self.args_of(plan, 'healthcheck_run'), [])

    # ================= 确定性、只读、谁能调 =================
    def test_plan_is_deterministic(self):
        """P-250、P-270、P-271、P-272：同一个包、同一份答案连调两次，回执逐字节相同；答案 JSON 的键顺序倒过来，结果还是逐字节相同；digest 是 sha256: 加 64 位小写十六进制，
        等于去掉 digest 的 plan 按 17.4 序列化后的 SHA-256。"""
        self.ready()
        d = self.full(); answers = self.ans(nick='阿福', mode='lite', extras=True)
        plan = self.good(d, answers); a = self.raw
        self.good(d, answers); b = self.raw
        self.good(d, dict(reversed(list(answers.items())))); c = self.raw
        self.assertEqual(a, b); self.assertEqual(a, c)
        self.assertRegex(plan['digest'], r'^sha256:[0-9a-f]{64}$')
        rest = {k: v for k, v in plan.items() if k != 'digest'}
        canon = json.dumps(rest, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.assertEqual(plan['digest'], 'sha256:' + hashlib.sha256(canon).hexdigest())
        other = self.good(d, self.ans(nick='阿贵', mode='lite', extras=True))
        self.assertNotEqual(other['digest'], plan['digest'], '答案不同，digest 不同')

    def test_validate_and_plan_are_read_only(self):
        """开头“只读命令”、P-219、P-243：validate、plan（成功的和失败的）前后，实例的配置、状态目录、任务目录、登记的动作、常驻提示词和项目仓库都没变；包目录没变；
        体检里的命令没被执行；假的智能体程序一次没被执行（call 里每次都核对）。"""
        self.ready(); self.lead()
        mark = self.tmp / 'healthcheck-ran'
        d = self.full(put('healthcheck', 5, 'run', f'touch {mark}'))
        self.assertIs(self.validate(self.tiny())['ok'], True)   # 先把主控这一轮的收件格开好，再拍快照
        def tree(): return {str(p): (p.read_bytes() if p.is_file() else None) for p in sorted(d.rglob('*'))}
        s, t = self.snap(), tree()
        self.assertIs(self.validate(d)['ok'], True)
        self.good(d)
        self.bad1(d, 'E_ANSWER_MISSING', 'answers.repo', via='plan', answers={})
        self.bad1(self.full(put('zz_extra', 1)), 'E_UNKNOWN_FIELD', 'zz_extra')
        self.assertEqual(self.snap(), s)
        self.assertEqual(tree(), t)
        self.assertFalse(mark.exists(), '计划只列出体检，不执行（P-219）')
        self.assertFalse((self.e.repo / 'ACC_RULES.md').exists(), '种子文件没被写进项目')

    def test_only_owner_chat_coordinator_can_call(self):
        """开头“只有主人私聊链上的主控能调这两条命令”：成员（项目主负责人）的任务会话、不属于成员的任务会话里调 validate 和 plan 都被拒（ok 为假、说了原因、不给计划）；
        同一个包在主人私聊的主控那一轮是成功的。"""
        d = self.full()
        self.assertIs(self.validate(d)['ok'], True); self.good(d)
        for who in ('lead', 'task'):
            for do, answers in (('validate', None), ('plan', self.ans())):
                with self.subTest(who=who, do=do):
                    rec = self.call(do, d, answers=answers, who=who, strict=False)
                    self.assertIs(rec['ok'], False, rec)
                    self.assertTrue(rec.get('error') or rec.get('errors'), rec)
                    self.assertNotIn('plan', rec); self.assertNotIn('id', rec)

    def test_colleague_turn_cannot_call(self):
        """P-283：主人私聊里的主控能调；别人的私聊、群里（哪怕是主人发言）这一轮里主控调 validate、plan 都被拒。"""
        d = self.full()
        af = self.tmp / 'answers-turn.json'; af.write_text(json.dumps(self.ans(), ensure_ascii=False), encoding='utf-8')
        cmds = [['pack', '--do', 'validate', '--dir', str(d)], ['pack', '--do', 'plan', '--dir', str(d), '--answers-file', str(af)]]
        def turn(**kw):
            self.outs.clear()
            self.turns([('好', [(c, '') for c in cmds])])
            self.say('看看这个包', **kw)
            self.assertEqual(len(self.outs), 2, '夹具：这一轮里两条命令都该跑过')
            recs = []
            for r in self.outs:
                lines = [l for l in r.stdout.splitlines() if l.strip()]
                self.assertEqual(len(lines), 1, f'回执应当是标准输出里的一行 JSON：{r.stdout[:500]!r} {r.stderr[-300:]!r}')
                recs.append(json.loads(lines[0]))
            return recs
        for rec in turn(): self.assertIs(rec.get('ok'), True, rec)
        for name, kw in (('别人的私聊', {'sender': TT.A.MATE}), ('主人所在的群', {'chat': 'oc_g', 'chat_type': 'group'}), ('同事所在的群', {'sender': TT.A.MATE, 'chat': 'oc_g', 'chat_type': 'group'})):
            with self.subTest(case=name):
                for rec in turn(**kw):
                    self.assertIs(rec.get('ok'), False, rec)
                    self.assertTrue(rec.get('error') or rec.get('errors'), rec)
                    self.assertNotIn('plan', rec); self.assertNotIn('id', rec)


if __name__ == '__main__':
    unittest.main()
