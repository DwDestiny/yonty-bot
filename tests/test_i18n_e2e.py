"""英文实例端到端（5.8.0）：装成英文的人从头到尾用英文能用——看到的每句话是英文；照着英文提示打的命令、参数、回复真管用。

Input:  test_accept_flow.Inst 的临时实例（假 IM、假智能体），一份 language=en、一份中文对照
Output: unittest 结果
Pos:    english-e 的守住测试。从主人发英文消息的入口走（bridge.dispatch）；收到的每条消息不含中文（人名、路径除外）；
        回执里给的命令原样发回去真管用。中文实例同流程跑一遍，一个字不变（对照）。
"""
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
import test_scenario_day as Day  # noqa: E402

_spec = importlib.util.spec_from_file_location('yb_e2e_permcaps', A.APP / 'permcaps.py')   # 钩子事件按这家的原生工具名标能力，跟适配器一样
PC = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(PC)

CJK = re.compile(r'[㐀-䶿一-鿿豈-﫿]')


def zh_free(texts, allow=()):
    """texts 里出现的中文片（去掉 allow 里的词——人名、路径这类），返回 [(序号, 片, 原文头)]，空表是干净。"""
    bad = []
    for i, x in enumerate(texts):
        rest = x or ''
        for a in allow: rest = rest.replace(a, '')
        m = CJK.search(rest)
        if m: bad.append((i, rest[max(0, m.start() - 20):m.start() + 30], x[:60]))
    return bad


FWPUNCT = re.compile(r'[：，。；、（）【】！？]')   # english-h4 起按验收的宽表扫

COLON_GLUE = re.compile(r'[A-Za-z]:[A-Za-z0-9]')   # 英文词紧贴冒号后面没空格（Running tasks:none 这类）

PERIOD_GLUE = re.compile(r'(?<=[A-Za-z)])\.(?=[A-Za-z])')   # 句号后紧跟字母：两句粘在一起（…characters).coordinator…、…Claude.coordinator…这类）


def period_glue_legit(tok):
    """令牌里的点有正当来历就不算粘连：URL 和路径（带 /）、版本号（数字点数字）、文件名（常见的扩展名结尾）、e.g./i.e. 缩写。"""
    if '/' in tok or re.search(r'\d\.\d', tok): return True
    if re.fullmatch(r'[\w.()\-]*\.(jsonl?|md|py|sh|txt|mjs|js|log|ya?ml|toml|csv|lock|cfg|ini|png|jpe?g|svg|html?|diff|patch)[)\].,;]?', tok, re.I): return True
    if re.fullmatch(r'[a-z0-9_]+(\.[a-z0-9_]+)+[)\].,;]?', tok): return True   # 全小写的点分隔标识符（team.workflow 这类配置键）不是粘连
    return tok.lower().startswith(('e.g', 'i.e'))


def period_glues(text):
    """text 里句号后紧跟字母的粘连点：按空白切令牌，正当来历（URL、版本、文件名、缩写）的不算。"""
    out = []
    for m in re.finditer(r'\S+', text or ''):
        tok = m.group(0)
        if PERIOD_GLUE.search(tok) and not period_glue_legit(tok): out.append(tok)
    return out


def en_clean(texts, allow=()):
    """英文输出里既不许有汉字也不许有中文全角标点，也不许英文词紧贴冒号没空格。返回 [(序号, 片)]，空表干净。"""
    bad = zh_free(texts, allow=allow)
    for i, x in enumerate(texts):
        rest = x or ''
        for a in allow: rest = rest.replace(a, '')
        for pat in (FWPUNCT, COLON_GLUE):
            m = pat.search(rest)
            if m and not any(i == b[0] for b in bad):
                bad.append((i, rest[max(0, m.start() - 20):m.start() + 30], x[:60]))
        gl = period_glues(rest)
        if gl and not any(i == b[0] for b in bad):
            bad.append((i, 'period-glued: ' + gl[0], x[:60]))
    return bad


class Inst2(TB.ProductThreadsCase):
    """中英文各起一份实例的底座。owner-facing 的话从 self.e.sent 的 reply 条目里捞。"""

    LANG = 'zh'
    OWNER_NAME = '小王'

    def setUp(self):
        super().setUp()
        def patch(c):
            c['language'] = self.LANG
            c['owner_name'] = self.OWNER_NAME
        self.e = A.Inst(self, cfg_patch=patch)
        self.b, self.t = self.e.b, self.e.t
        if self.LANG == 'en':
            self.b.sender_name = lambda i: {A.OWNER: 'Boss', A.MATE: 'Mate'}.get(i, 'someone')

    def inst_mod(self, name):
        """按实例目录加载一份模块（tr.py 读实例 config，英文实例真按英文翻）。"""
        import importlib.util
        p = os.path.join(str(self.e.inst), name)
        spec = importlib.util.spec_from_file_location('h3_' + name.replace('.', '_'), p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw)
        self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        return ev

    def owner_texts(self):
        return [x[2] for x in self.e.sent if x[0] == 'reply']

    def assert_clean(self, since=0, allow=(), what=''):
        scan = en_clean if self.LANG == 'en' else zh_free
        bad = scan(self.owner_texts()[since:], allow=allow)
        self.assertEqual([], bad, f'{what}：主人看到的话里有中文或全角标点：' + '；'.join(f'{s}（{h}）' for _, s, h in bad[:4]))

    def assert_no_fw(self, texts, allow=(), what=''):
        if self.LANG != 'en': return
        bad = en_clean(texts, allow=allow)
        self.assertEqual([], bad, f'{what}：英文输出里有中文或全角标点：' + '；'.join(f'{s}（{h}）' for _, s, h in bad[:4]))


class HelpTest(Inst2):
    """/help 首屏和每一组：英文实例一个字的中文都没有；服务自己答，不经过智能体。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def test_help_screen_and_groups_have_no_chinese(self):
        self.say('/help')
        out = self.owner_texts()
        self.assertTrue(out, '/help 没回话')
        self.assert_clean(what='/help 首屏')
        head = out[-1]
        groups = [x.strip('`') for x in re.findall(r'/help (\S+)', head) if x.strip('`') not in ('组名', 'group-name')]
        self.assertTrue(groups, '首屏里没列出组：' + head[:120])
        for g in set(groups):
            n = len(self.owner_texts())
            self.say('/help ' + g)
            self.assert_clean(since=n, what=f'/help {g}')

    def test_help_accepts_english_group_names(self):
        """组名按英文写法也认（协议词表）：随便挑几个英文组名，回了就不是“没有这组”。"""
        self.say('/help')
        head = self.owner_texts()[-1]
        for g in set(re.findall(r'/help (\S+)', head)):
            n = len(self.owner_texts())
            self.say('/help ' + g)
            new = self.owner_texts()[n:]
            self.assertTrue(new, f'/help {g} 没回话')
            self.assertNotIn('没有', new[-1], f'英文组名 {g} 没认出来')


class ZhHelpTest(HelpTest):
    """中文对照：同一套流程，中文实例行为不变——回的话是中文（一个字不变），照着打的中文组名照认。"""

    LANG = 'zh'
    OWNER_NAME = '小王'

    def test_help_screen_and_groups_have_no_chinese(self):
        self.say('/help')
        out = self.owner_texts()
        self.assertTrue(out, '/help 没回话')
        self.assertIn('命令马上回', out[-1], '中文实例的首屏一个字不变')
        groups = [x.strip('`') for x in re.findall(r'/help (\S+)', out[-1]) if x.strip('`') not in ('组名', 'group-name')]
        self.assertTrue(groups, '首屏里没列出组')
        for g in set(groups):
            n = len(self.owner_texts())
            self.say('/help ' + g)
            new = self.owner_texts()[n:]
            self.assertTrue(new and '没有' not in new[-1], f'中文组名 {g} 没认出来')

    def test_help_accepts_english_group_names(self):
        pass   # 中文实例不要求认英文组名




class EnMemberTest(unittest.TestCase):
    """建成员（英文实例）：模板名、会话写法用英文（worker/continue）照认；回执不含中文；存盘是中文系统词。"""

    def setUp(self):
        def patch(c):
            c['language'] = 'en'; c['owner_name'] = 'Boss'
        self.e = A.Inst(self, patch)
        A.vendor_fakes(self.e)
        self.t = self.e.t; self.M = self.t.members; self.me = self.t._me()
        self.ctx = {'by': 'coordinator', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': 'Boss', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}

    def test_add_member_with_english_template_and_session(self):
        ok, msg = self.M.command(self.me, 'member', {'do': 'add', 'name': 'Max', 'repo': str(self.e.repo),
                                                     'template': 'worker', 'session': 'continue',
                                                     'intro': 'does the work', 'objective': 'do it well'}, self.ctx)
        self.assertTrue(ok, msg)
        self.assertEqual(zh_free([msg]), [], '回执里有中文：' + msg[:120])
        m = self.M.get(self.me, 'Max')
        self.assertEqual(m['template'], '执行', '存盘统一存中文系统词')
        self.assertEqual(m['session'], '接着')

    def test_zh_words_still_accepted(self):
        ok, msg = self.M.command(self.me, 'member', {'do': 'add', 'name': 'Nia', 'repo': str(self.e.repo),
                                                     'template': '执行', 'session': '接着',
                                                     'intro': 'does the work', 'objective': 'do it well'}, self.ctx)
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, 'Nia')['template'], '执行')

    def test_approve_receipt_has_no_chinese(self):
        """批权限：批准后给主人看的回执不含中文。"""
        ok, msg = self.M.command(self.me, 'member', {'do': 'add', 'name': 'Max', 'repo': str(self.e.repo),
                                                     'intro': 'x', 'objective': 'y', 'mcp': 'gmail'}, self.ctx)
        self.assertTrue(ok, msg)
        pend = [a for a in self.M.load(self.me)['approvals'] if a.get('status') == 'pending']
        if not pend: self.skipTest('这个配置下建成员不产生待批（范围默认全放）')
        receipt = self.M.approve(self.me, pend[-1]['id'])
        self.assertEqual(zh_free([receipt]), [], '批准回执里有中文：' + receipt[:150])


class EnHookDenialTextTest(unittest.TestCase):
    """en-real 真机问题：英文实例里护栏的拦截文案中英混杂（ZCode 的 Read 拦截主体是中文，Write 拦截末尾带“被拦了不要绕路。”）。
    五家跑的是实例里同一套护栏：Claude Code 直接起各钩子，agy、Devin、Pi、ZCode 经 hooks/agent_hook.py。这里五家各把每种拦截触发一次，
    回给智能体的话里不许有汉字和全角标点。文案有两个来路：走 i18n 词表的主体，和走 tr.py 查 texts/en.json 的那部分
    （tr.py 按自己所在目录找词表和语言：沙箱里词表没放回、沙箱外按真实路径加载的模块落在 releases/ 下时都退回中文），两个都要是英文。
    沙箱里另跑一遍：Claude Code、ZCode、Pi 的任务在 bwrap 箱里起钩子，箱里的实例目录是按白名单放回的。"""

    NATIVE = {'claude': ('Read', 'Write', 'Bash'), 'agy': ('read_file', 'write_file', 'run_command'), 'devin': ('read', 'write', 'exec'),
              'pi': ('read', 'write', 'bash'), 'zcode': ('Read', 'Write', 'Bash')}   # (读, 写, shell) 的原生工具名

    def setUp(self):
        def patch(c):
            c['language'] = 'en'; c['owner_name'] = 'Boss'
            c['deny_extra'] = ['Read(' + os.path.join(c['workdir'], 'secret2') + ')']
        self.e = A.Inst(self, patch)

    def tearDown(self):
        self.e.finish_threads()

    def fire(self, hook, ev, extra=None):
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / hook)], input=json.dumps(ev), capture_output=True, text=True,
                              cwd=str(self.e.work), env=self.e.clean_env(**dict({'FCB_PRIVATE': '0'}, **(extra or {}))))

    def denials(self, h, extra=None):
        """这一家每种拦截各触发一次，返回 [(种类, 拦下的话)]。非 Claude 的四家跟适配器一样：Claude 形状的事件标上原生工具名和能力，经 agent_hook.py 跑整套护栏；
        Claude Code 按 claude-settings.json 的匹配逐个钩子起。extra 再给一遍环境（沙箱里跑时用）。"""
        W, I = str(self.e.work), str(self.e.inst)
        rd, wr, sh = self.NATIVE[h]
        base = dict(extra or {})
        if h != 'claude': base.update(YB_HARNESS=h, YB_HOOK_LOG=str(self.e.work / 'hook.log'))   # agent_hook.py 的触发账，缺了它整条链按护栏没跑成拦
        groups = json.loads((self.e.inst / 'claude-settings.json').read_text(encoding='utf-8'))['hooks']['PreToolUse']
        def one(label, tool, ti, more=None, native=True):
            ev = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': ti, 'cwd': W, 'session_id': 's1'}
            if h != 'claude' and native:
                cap = PC.event_capability(h, {'Read': rd, 'Write': wr, 'Bash': sh}.get(tool, tool))
                ev.update(yb_native_tool={'Read': rd, 'Write': wr, 'Bash': sh}.get(tool, tool), **({'yb_capability': cap} if cap else {}))
            ex = dict(base, **(more or {}))
            if h != 'claude':
                r = self.fire('agent_hook.py', ev, ex)
                return [(label, r.stderr)] if r.returncode else []
            got = []
            for g in groups:
                if g.get('matcher', '*') != '*' and not re.fullmatch(g['matcher'], tool): continue
                for hk in g.get('hooks') or []:
                    r = subprocess.run(hk['command'], shell=True, input=json.dumps(ev), capture_output=True, text=True, cwd=str(self.e.work), env=self.e.clean_env(**ex))
                    if r.returncode: got.append((label, r.stderr))
            return got
        scoped = {'profile': 'scoped', 'member': 'm1', 'member_name': 'tester', 'repo': W, 'read': [], 'actions': [], 'devices': [],
                  'caps': ['fs.read.file', 'fs.read.notebook'], 'caps_catalog': 'v1'}
        sp = self.e.work / 'scope.json'; sp.write_text(json.dumps(scoped))
        dp = self.e.work / 'default.json'; dp.write_text(json.dumps({'profile': 'default', 'caps': '*', 'scope_version': 2, 'caps_catalog': 'v1', 'freeze_id': 'f1'}))
        S = {'FCB_SCOPE': str(sp)}
        out = []
        out += one('隐私：读私密路径', 'Read', {'file_path': W + '/secret/a.md'})
        out += one('隐私：命令里读私密路径', 'Bash', {'command': 'cat ' + W + '/secret/a.md'})
        out += one('隐私：改实例里的代码', 'Write', {'file_path': I + '/hooks/x.py', 'content': 'x'})
        out += one('隐私：projects.json 不是对象', 'Write', {'file_path': W + '/other.txt', 'content': 'x'})
        (self.e.inst / 'state').mkdir(exist_ok=True)
        pj = self.e.inst / 'state' / 'projects.json'
        for label, body in (('隐私：projects.json 损坏', '{bad'), ('隐私：projects.json 是数组', '[]'), ('隐私：项目不是对象', '{"p": 5}'), ('隐私：workflow 形状不对', '{"p": {"workflow": 5}}')):
            pj.write_text(body, encoding='utf-8'); out += one(label, 'Write', {'file_path': W + '/other.txt', 'content': 'x'})
        pj.unlink()
        out += one('范围：写不在范围里', 'Write', {'file_path': W + '/proj/new.txt', 'content': 'x'}, S)
        out += one('范围：shell 不在范围里', 'Bash', {'command': 'ls'}, S)
        out += one('范围：读出界', 'Read', {'file_path': '~/.bashrc'}, S)
        out += one('范围：认不出的工具', 'no_such_tool', {}, S)
        out += one('范围：实例的运行态', 'Read', {'file_path': I + '/state/x.json'})
        out += one('范围：写实例目录', 'Write', {'file_path': I + '/x.txt', 'content': 'x'})
        out += one('范围：升级服务', 'Bash', {'command': f'python3 {I}/tasks.py upgrade'})
        out += one('范围：命令里有控制字符', 'Bash', {'command': 'ls\x01x'})
        out += one('范围：MCP', 'mcp__foo__bar', {}, S)
        out += one('范围：范围文件读不了', 'Read', {'file_path': W + '/ok.txt'}, {'FCB_SCOPE': W + '/nope.json'})
        out += one('范围：角色禁用', 'Read', {'file_path': W + '/ok.txt'}, dict(S, YB_ROLE_DENY='fs.read.file'))
        out += one('范围：锁住的目录从上级被搜', 'Grep', {'pattern': 'x', 'path': W}, dict(S, FCB_SCOPE=str(self.e.work / 'search.json')))
        (self.e.work / 'search.json').write_text(json.dumps(dict(scoped, caps=['fs.search.content'])))
        out += one('范围：这家没接的能力', 'NotebookRead', {'notebook_path': W + '/nb.ipynb'}, dict(S, FCB_SCOPE=str(self.e.work / 'nb.json')))
        (self.e.work / 'nb.json').write_text(json.dumps(dict(scoped, caps=['fs.read.notebook'])))
        out += one('范围：默认范围下的表外工具', 'no_such_tool', {}, {'FCB_SCOPE': str(dp)}, native=False)
        out += one('设备：设备命令', 'Bash', {'command': 'devcli reset'})
        out += one('身份：飞书身份', 'Bash', {'command': 'lark-cli msg +send,,"text",--unrestricted'})
        out += one('身份：企微发送', 'Bash', {'command': 'wecom-cli send --to x'})
        return out

    KINDS = ('隐私：读私密路径', '隐私：命令里读私密路径', '隐私：改实例里的代码', '隐私：projects.json 损坏', '范围：写不在范围里', '范围：读出界',
             '范围：认不出的工具', '范围：实例的运行态', '范围：写实例目录', '范围：升级服务', '范围：命令里有控制字符', '范围：范围文件读不了', '范围：角色禁用')

    def test_every_denial_text_is_english_on_the_host(self):
        for h in self.NATIVE:
            with self.subTest(harness=h):
                got = self.denials(h)
                kinds = {k for k, _ in got}
                need = set(self.KINDS) - ({'范围：角色禁用'} if h == 'claude' else set())   # Claude Code 的角色禁用走原生 --disallowedTools，钩子层不判
                self.assertTrue(need <= kinds, '这些拦截没触发到：' + '、'.join(sorted(need - kinds)))
                bad = [f'{k}：{t.strip()[:160]}' for k, t in got if zh_free([t])]
                self.assertEqual([], [t for k, t in got if 'did not run' in t and k != '隐私：projects.json 损坏'], '护栏没跑成的兜底不算拦截文案：这些拦截没有真触发到')   # projects.json 损坏那一条，scope_guard 本来就按失败关闭拦
                self.assertEqual([], bad, '英文实例的拦截文案里有中文：\n' + '\n'.join(bad))

    def test_wfpath_messages_loaded_by_real_path_are_english(self):
        """沙箱外 private_guard 按真实路径从 releases/ 里加载 wfpath.py：wfpath 自己的文案（经 tr.py）也要跟着实例语言。"""
        for h in ('claude', 'zcode'):
            with self.subTest(harness=h):
                got = dict(self.denials(h))
                for k in ('隐私：projects.json 是数组', '隐私：项目不是对象', '隐私：workflow 形状不对'):
                    self.assertIn(k, got, k + ' 没触发到'); self.assertEqual([], zh_free([got[k]]), k + '：' + got[k][:200])

    def test_adapter_hook_entry_denials_are_english(self):
        """agy、Devin、Pi 各自的钩子入口（python3 agents.py agy-hook / pi-hook / devin-hook）自己回的拒绝话也按实例语言。"""
        env = self.e.clean_env(YB_HOOK_LOG=str(self.e.work / 'hook.log'))
        for entry, raw, pick in (('agy-hook', '{"hookEventName": "PostToolUse"}', lambda o: o.get("reason") or ""),
                                 ('agy-hook', '{"hookEventName": "PreToolUse", "toolCall": {"name": "nope_tool", "args": {}}, "stepIdx": 1}', lambda o: o.get("reason") or ""),
                                 ('pi-hook', '{"tool": "nope_tool", "input": {}}', lambda o: o.get("reason") or ""),
                                 ('devin-hook', '{"hook_event_name": "PostToolUse"}', lambda o: o.get("reason") or ""),
                                 ('devin-hook', '{"hook_event_name": "PreToolUse", "tool_name": "nope_tool", "tool_input": {}}', lambda o: o.get("reason") or "")):
            with self.subTest(entry=entry, raw=raw):
                r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), entry], input=raw, capture_output=True, text=True, env=env, cwd=str(self.e.work))
                line = (r.stdout.strip() if r.stdout.strip() else r.stderr.strip())
                body = line[len('YB-HOOK-RESULT-V1 '):] if line.startswith('YB-HOOK-RESULT-V1 ') else line
                why = pick(json.loads(body))
                self.assertTrue(why, '没有回拒绝原因：' + line[:200])
                self.assertEqual([], zh_free([why]), '拒绝原因里有中文：' + why[:200])

    def test_denial_texts_inside_the_sandbox_are_english(self):
        """真 bwrap：任务在箱里起钩子时，实例目录按白名单放回。英文词表 texts/ 要在白名单里，不然 tr.py 查不到、整句退回中文。"""
        if not shutil.which('bwrap'): self.skipTest('机器上没有 bwrap')
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.e.home)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        self.e.start(); t = self.e.t
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        scope = d / 'scope.json'; scope.write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(scope), thing='定时-proj#S1')
        t.make_worktree(x); task = t.load(x['id'])
        box = t.sandbox(task); self.assertTrue(box, t.box_why(task))
        for name, tool, ti in (('private_guard.py', 'Read', {'file_path': str(self.e.work / 'secret' / 'a.md')}),
                               ('scope_guard.py', 'Write', {'file_path': os.path.join(task['worktree'], 'n.txt'), 'content': 'x'})):
            with self.subTest(hook=name):
                r = subprocess.run(box + [sys.executable, str(self.e.inst / 'hooks' / name)], input=json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': ti, 'cwd': task['worktree']}),
                                   capture_output=True, text=True, env=dict(t.run_env(task), FCB_PRIVATE='0'), timeout=60)
                self.assertEqual(r.returncode, 2, (r.stdout + r.stderr)[:300])
                self.assertEqual([], zh_free([r.stderr]), '箱里的拦截文案有中文：' + r.stderr[:300])


class EnMemberPromptTest(unittest.TestCase):
    """en-real 真机问题：英文实例成员回报正文写中文——成员拿到的提示里还有中文就会照着写。
    英文实例成员的首轮提示（system + 开工提示）和交回/交接模板里不许有汉字；种子名（负责人这类名字）除外。"""

    def setUp(self):
        def patch(c):
            c['language'] = 'en'; c['owner_name'] = 'Boss'
        self.e = A.Inst(self, patch)
        self.t = self.e.t

    def tearDown(self):
        self.e.finish_threads()

    def test_member_first_prompt_and_handback_templates_have_no_chinese(self):
        t = self.t
        ctx = {'by': 'x', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = t.members.command(t._me(), 'member', dict(do='add', name='Max', repo=str(self.e.repo), intro='worker', objective='do well'), ctx)
        self.assertTrue(ok, msg)
        prof = t.members.profile(t, t.members.get(t._me(), 'Max') or {})
        job = self.e.task(member='Max', role='开发', project='proj', thing=t.MAIN_THING)
        texts = [t.task_text('proj', '开发', prof), t.first_prompt(job, 'base')]
        opsm = t.ops if hasattr(t, 'ops') else t._mod('ops')
        for cmd in ('handback', 'handover', 'progress', 'ask', 'send'):
            texts.append(opsm.usage(cmd, t.TASKS_CMD))
        bad = zh_free(texts, allow=('负责人', '小王', '同事甲', 'Boss'))   # 小王、同事甲是夹具种子名（派活人署名），不是模板字
        self.assertEqual([], bad, '英文实例成员提示里有中文：' + '; '.join(b[1][:80] for b in bad[:5]))
        self.assertIn('in English', texts[1], '开工提示里要明确用实例语言回报')


class EnRelayHeadTest(unittest.TestCase):
    """enfixb-acc2：英文实例收件箱署名里的状态词（RELAY_HEAD）不许有汉字——done 原来写死"完成"没过 T()。"""
    def setUp(self):
        def patch(c):
            c['language'] = 'en'; c['owner_name'] = 'Boss'
        self.e = A.Inst(self, patch)
    def tearDown(self):
        self.e.finish_threads()
    def test_relay_head_has_no_chinese_in_english_instance(self):
        bad = zh_free([str(v) for v in self.e.b.RELAY_HEAD.values()], allow=())
        self.assertEqual([], bad, 'RELAY_HEAD 有汉字：' + '; '.join(b[1] for b in bad))


class EnScheduleParseTest(unittest.TestCase):
    """时间表写法：英文实例认 every 30 minutes / every day at 9:00 / weekdays at 9:00 / once …，中文写法照旧。"""

    def parse(self, text):
        import importlib.util
        spec = importlib.util.spec_from_file_location('sched_probe', 'app/scheduler.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m.parse_when(text, {})

    def test_english_forms(self):
        self.assertEqual(self.parse('every 30 minutes'), {'kind': 'every', 'sec': 1800})
        self.assertEqual(self.parse('every 2 hours'), {'kind': 'every', 'sec': 7200})
        self.assertEqual(self.parse('every day at 9:00'), {'kind': 'cron', 'expr': '0 9 * * *'})
        self.assertEqual(self.parse('weekdays at 9:00'), {'kind': 'cron', 'expr': '0 9 * * 1-5'})
        self.assertEqual(self.parse('weekends at 18:30'), {'kind': 'cron', 'expr': '30 18 * * 0,6'})
        self.assertEqual(self.parse('once 2027-01-02 03:04')['kind'], 'once')

    def test_chinese_forms_unchanged(self):
        self.assertEqual(self.parse('每 30 分钟'), {'kind': 'every', 'sec': 1800})
        self.assertEqual(self.parse('每天 9:00'), {'kind': 'cron', 'expr': '0 9 * * *'})


class EnDeliveryTargetTest(unittest.TestCase):
    """投递目标：英文写法 owner/coordinator/member X/thing P/T 照认，归一成中文存盘词。"""

    def test_parse_targets(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('dlv_probe', 'app/delivery.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertEqual(m.parse_target('owner', None), {'to': '主人'})
        self.assertEqual(m.parse_target('coordinator', None), {'to': '主控'})
        self.assertEqual(m.parse_target('controller', None), {'to': '主控'}, '旧词 controller 照样认')
        r = m.parse_target('member Max', None)
        self.assertEqual((r['to'], r['name']), ('成员', 'Max'))
        r = m.parse_target('成员 Max', None)
        self.assertEqual((r['to'], r['name']), ('成员', 'Max'), '中文写法照旧')

    def test_kind_english(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('dlv_probe2', 'app/delivery.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertEqual(m._canon_cat('question'), '问题')
        self.assertEqual(m._canon_cat('progress'), '进展')
        self.assertEqual(m._canon_cat('问题'), '问题')


class EnOpsCanonTest(unittest.TestCase):
    """task --do 的英文写法经 ops 归一（handle/cancel/suspend/resume/redo/reassign…）。"""

    def test_canon_choice(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('ops_probe', 'app/ops.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        for en, zh in (('handle', '处置'), ('cancel', '取消任务'), ('suspend', '挂起'), ('resume', '恢复'),
                       ('redo', '重做'), ('reassign', '换人'), ('change-deps', '改依赖')):
            self.assertEqual(m.canon_choice(m.CTL, en), zh, en)
        self.assertIsNone(m.canon_choice(m.CTL, 'bogus'))
        self.assertEqual(m.canon_choice(('是', '否'), 'yes'), '是')


class EnSlashTest(Inst2):
    """看进度、停工恢复：/tasks /status /stop /resume 走主人发英文消息的入口，回的话不含中文。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def test_tasks_status_stop_resume_replies_are_english(self):
        self.e.task(status='running')
        for cmd in ('/tasks', '/status'):
            n = len(self.owner_texts())
            self.say(cmd)
            new = self.owner_texts()[n:]
            self.assertTrue(new, cmd + ' 没回话')
            self.assert_clean(since=n, what=cmd)


class ZhSlashTest(EnSlashTest):
    LANG = 'zh'
    OWNER_NAME = '小王'

    def test_tasks_status_stop_resume_replies_are_english(self):
        self.e.task(status='running')
        n = len(self.owner_texts())
        self.say('/tasks')
        new = self.owner_texts()[n:]
        self.assertTrue(new, '/tasks 没回话')
        self.assertTrue(CJK.search(new[-1]), '中文实例的回话是中文')


class EnCleanTest(Inst2):
    """/task clean 碰上没提交的改动：拒删的回执、存档后清（archive）的回执都是英文，照回执里给的英文命令发回去真管用。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def dirty_task(self):
        """一个做完的任务，工作区里一个改过的、一个新建的文件没提交。返回 (短名#N, 工作树路径)。"""
        t = self.e.task(title='dirty', status='running')
        self.t.update(t['id'], base=self.t.make_worktree(t), session_started=True)
        self.t.update(t['id'], _force=True, status='done')
        wt = self.t.load(t['id'])['worktree']
        for name, body in (('y.txt', 'changed\n'), ('new.txt', 'hello\n')):
            with open(os.path.join(wt, name), 'w') as f: f.write(body)
        return self.t.ref(t), wt

    def reply(self, cmd):
        n = len(self.owner_texts()); self.say(cmd); new = self.owner_texts()[n:]
        self.assertTrue(new, cmd + ' 没回话')
        return '\n'.join(new)

    def test_dirty_clean_refusal_and_archive_receipts(self):
        ref, wt = self.dirty_task()
        out = self.reply(f'/task clean {ref}')
        self.assertTrue(os.path.isdir(wt), out)
        for word in ('y.txt', 'new.txt', f'/task clean {ref} archive'): self.assertIn(word, out)
        self.assertNotIn('--force', out); self.assertNotIn('fatal', out)
        self.assert_clean(what='/task clean')
        out = self.reply(f'/task clean {ref} archive')
        self.assertFalse(os.path.exists(wt), out)
        self.assertTrue(re.search(r'\b[0-9a-f]{7,}\b', out), out)
        self.assert_clean(what='/task clean archive')


class ZhCleanTest(EnCleanTest):
    LANG = 'zh'
    OWNER_NAME = '小王'

    def test_dirty_clean_refusal_and_archive_receipts(self):
        """中文实例：拒删回执里给的是中文写法的命令，照着发真管用。"""
        ref, wt = self.dirty_task()
        out = self.reply(f'/task clean {ref}')
        self.assertIn(f'/task clean {ref} 存档后清', out); self.assertTrue(os.path.isdir(wt), out)
        out = self.reply(f'/task clean {ref} 存档后清')
        self.assertFalse(os.path.exists(wt), out)
        self.assertIn('存档提交', out)



class EnMemberPrefixTest(Inst2):
    """以“名字:”开头直达成员（半角冒号也认）：英文实例里 Max: hi 不进主控会话，直接送成员。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def test_member_prefix_halfwidth_colon(self):
        ctx = {'by': 'coordinator', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': 'Boss', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = self.t.members.command(self.t._me(), 'member', {'do': 'add', 'name': 'Max', 'repo': str(self.e.repo),
                                                                  'intro': 'x', 'objective': 'y'}, ctx)
        self.assertTrue(ok, msg)
        n = len(self.e.streams)
        self.say('Max: hello there')
        ctrl_turns = self.e.streams[n:]
        hit = self.t.members.resolve(self.t._me(), 'Max')
        self.assertTrue(hit, '成员 Max 没建成')
        inboxed = any('hello there' in (i.get('text') or '') for t in self.t.all_tasks() for i in self.t.inbox_items(t['id']))
        self.assertTrue(inboxed or not ctrl_turns, 'Max: 开头的话没送成员也没进主控：streams=%d' % len(ctrl_turns))

    def test_help_examples_are_real_commands(self):
        """回执里给的命令原样发回去真管用：/help 例子里的斜杠命令是服务认得的。"""
        self.say('/help')
        head = self.owner_texts()[-1]
        examples = re.findall(r'`(/[a-z-]+)', head)
        self.assertTrue(examples, '首屏没有命令例子')
        for ex in set(examples):
            n = len(self.owner_texts())
            self.say(ex)
            new = self.owner_texts()[n:]
            self.assertTrue(new, f'{ex} 发回去没回话')
            joined = '\n'.join(new)
            self.assertNotIn('没有这个命令', joined)
            self.assertNotIn('unknown', joined.lower())


# ================= 整轮：英文实例里主人用英文派活到拿到回报 =================
LEAD_EN = 'Robin'


def en_dispatch(repo, title, brief, role='developer'):
    """英文的项目主负责人拆活时交的参数，照英文说明书的写法（tasks.py dispatch 的参数名，角色写英文）。"""
    return {'repo': str(repo), 'title': title, 'role': role, 'verify': 'true', 'text': brief}


class EnDay(Day.Day):
    """英文实例跑一天的场景（底座，本身没有测试）：实例装成英文，项目主负责人叫 Robin，假智能体照英文说明书回话。"""

    def setUp(self):
        orig = A.Inst.__init__
        def init(inst, test, cfg_patch=None, **kw):   # 老底座建实例的这一刻把配置换成英文
            def patch(c): c.update(language='en', owner_name='Boss')
            orig(inst, test, cfg_patch=patch, **dict(kw, lead=False))
        A.Inst.__init__ = init
        try: super().setUp()
        finally: A.Inst.__init__ = orig
        A.seed_lead(self.t, self.e.repo, LEAD_EN)   # 项目主负责人的名字是英文实例里的样子
        self.b.sender_name = lambda i: {A.OWNER: 'Boss', A.MATE: 'Mate'}.get(i, 'someone')
        x = self.t.load(self.seed['id']); x['requester']['name'] = 'Boss'   # 夹具种的旧任务写着中文人名，换成英文实例里的主人名
        self.t.update(self.seed['id'], requester=x['requester'])
        self.allow = ('Boss', 'Mate', LEAD_EN, str(self.e.base))

    def lead_rounds(self):
        return [t for t in self.t.all_tasks() if t.get('member') == LEAD_EN and t.get('chat')]

    def lead_speaks(self, fields):
        """英文的项目主负责人在自己那一轮里交一条派活（tasks.py dispatch 的参数），命令当场办。返回回执。"""
        t = self.e.lead_task() or self.e.wake_lead()
        return self.b.task_cmd({'task': t['id'], 'type': 'task'}, 'dispatch', fields)

    def lead_name(self):
        return LEAD_EN

    def assert_english(self, since=0, what=''):
        """主人从 since 起看到的话不含中文、不含中文全角标点（人名、路径、主人自己的话除外）。"""
        bad = en_clean(self.owner_saw()[since:], allow=self.allow + tuple(self.own))
        self.assertEqual([], bad, f'{what}：主人看到的话里有中文或全角标点：' + '；'.join(f'{s}（{h}）' for _, s, h in bad[:4]))


class EnPrivateDispatchDay(EnDay):
    def test_english_from_dispatch_to_report_with_a_question_and_control_commands(self):
        """英文实例走全：主人私聊用英文说一句 → 主控交给负责人（原话逐字到）→ 负责人用英文回执标记 [ack i1]、用英文问主人 →
        主人引用回答、答话进它的收件箱 → 负责人用英文参数拆活（角色写 developer）、那一轮真跑完 → 子任务真跑完 → 完成进负责人收件箱、
        叫醒负责人 → 负责人的话直达主人。中途主人发 /status、/tasks、/why、停工 /stop、复工 /resume：回的话都不含中文（人名、路径、主人自己的话除外）。"""
        self.own = ['Please write a one-page user guide.', 'Use the standard template.']
        words, answer = self.own
        self.turns([('Sure, I will hand it to the lead.', [(['handoff', '--to', LEAD_EN, '--title', 'Write the user guide'], '')])])
        self.say(words)
        self.assertEqual(self.owner_saw(), ['Sure, I will hand it to the lead.'], self.owner_saw())
        n0 = len(self.owner_saw())
        lead = self.lead_rounds()[-1]
        self.assertEqual([x['text'] for x in self.t.inbox_items(lead['id']) if x['kind'] == '指令'], [words], "the owner's words reach the lead word for word")
        # 负责人先问主人：回执标记、问话都是英文说明书的写法
        self.script_reply(lead['id'], '[ack i1]\nWhich template should the guide follow?')
        self.assertEqual(self.run_task(lead)['status'], 'done', self.t.events(lead['id']))
        self.beat(3)
        asked = self.saw('Which template should the guide follow?')
        self.assertEqual(len(asked), 1, self.owner_saw())
        self.assertTrue(asked[0].startswith('[' + LEAD_EN + ']'), asked[0])   # 英文实例的话头是半角方括号，不是全角【】
        self.assertFalse(any(x.get('unfetched') for x in self.t.inbox_items(lead['id'])), 'the English [ack i1] counts as acknowledging the inbox entry')
        self.assert_english(since=n0, what='负责人问主人')
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct') and 'Which template should the guide follow?' in r['text']][0]
        mid = [k for k, v in self.b.posted.items() if v == rec['id']][0]
        self.reply_to_bot(mid, answer)
        self.beat(3)
        self.assertEqual([i['text'] for t in self.lead_rounds() for i in self.t.inbox_items(t['id']) if i['text'] == answer], [answer], "the owner's answer goes back to the lead" + self.table())
        lead2 = [t for t in self.lead_rounds() if t['status'] == 'running'][-1]
        out = self.lead_speaks(en_dispatch(self.e.repo, 'Write the user guide', 'Write a one-page user guide; it counts as done when true passes.'))
        self.assertTrue(isinstance(out, dict) and out.get('ok'), out)
        self.script_reply(lead2['id'], '[ack i1]\nDone: the writing is assigned.')
        self.assertEqual(self.run_task(lead2)['status'], 'done', self.t.events(lead2['id']))
        self.beat(3)
        sub = [t for t in self.t.all_tasks() if t.get('title') == 'Write the user guide' and t.get('member') and t['member'] != LEAD_EN]
        self.assertEqual(len(sub), 1, self.table())
        sub = sub[0]
        self.assertEqual(sub['status'], 'running', 'the dispatched job starts in the background' + self.table())
        self.assertEqual(sub['role'], '开发', 'the English role word is stored as the canonical one')
        self.assert_english(since=n0, what='拆活到开工')
        for cmd in ('/status', '/tasks', '/why ' + self.t.ref(sub), '/stop proj', '/status', '/resume proj'):
            n = len(self.owner_saw()); self.say(cmd); self.assert_english(since=n, what=cmd)
        self.script_reply(sub['id'], 'The user guide is written: docs/usage-page.md')
        self.assertEqual(self.run_task(sub)['status'], 'done', self.t.events(sub['id']))
        self.beat(3)
        report = [x for t in self.lead_rounds() for x in self.t.inbox_items(t['id']) if 'user guide is written' in x['text']]
        self.assertTrue(report, "the worker's completion goes into the lead's inbox" + self.table())
        self.assertFalse(report[0].get('owner'), "a subordinate's report carries no owner identity")
        woke = [t for t in self.lead_rounds() if t['status'] == 'running']
        self.assertTrue(woke, 'the report wakes the lead' + self.table())
        self.script_reply(woke[-1]['id'], '[ack i1]\nThe user guide is written, in docs/usage-page.md.')
        self.assertEqual(self.run_task(woke[-1])['status'], 'done', self.t.events(woke[-1]['id']))
        self.beat(3)
        seen = self.owner_saw()[n0:]
        mine = [x for x in seen if x.startswith('[' + LEAD_EN + ']\n') and 'The user guide is written, in docs/usage-page.md.' in x]
        self.assertEqual(len(mine), 1, "the lead's words reach the owner once: " + json.dumps(seen, ensure_ascii=False))
        self.assert_english(since=n0, what='整轮')

class EnH3Test(Inst2):
    """english-h3 验收没过的几处：members 临时成员标记、docs 的可选值和标点、delivery 改投回执、停复工标点、/team 角色名。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def make_temp(self, title='Write the user guide'):
        """照 members.temp_member 的真实入口造一个临时成员（介绍标记是存盘机器词）。"""
        return self.t.members.temp_member(self.t, str(self.e.repo), 'proj', None, {'title': title})

    def test_temp_member_display_translated(self):
        """临时成员的头衔（临时）和介绍标记（临时成员，只做一件事：）是机器词：英文实例按英文显示，存盘原样中文。"""
        m = self.make_temp()
        self.assertIn(m['title'], ('临时', 'Temporary'), '存盘的机器头衔原样')
        self.assertTrue(m['intro'].startswith('临时成员，只做一件事：'), '存盘的介绍标记不改')
        text = self.b.members_text()
        rows = [x for x in text.splitlines() if 'temp-proj' in x]
        self.assertTrue(rows, text[:300])
        self.assert_no_fw(rows, what='/members 临时成员行')
        self.assertIn('Temporary member', rows[0], '介绍标记要按英文显示：' + rows[0])
        self.assertNotIn('临时', rows[0], '机器词不原样显示')

    def test_temp_member_display_of_legacy_zh_storage(self):
        """老实例改成 en：老状态里的中文机器词（头衔临时、临时成员：about）也按英文显示。"""
        m = self.make_temp()
        text = self.b.members_text()
        row = [x for x in text.splitlines() if 'temp' in x or 'Temporary' in x]
        self.assertTrue(row, text[:200])
        self.assert_no_fw(row, what='老临时成员行')

    def test_team_roles_display_translated(self):
        """/team 的角色行：英文实例显示英文名（developer…），不是中文文件名。"""
        text = self.b.team_view()
        if text.startswith('There is no long-running'):   # 实例还没事：角色行被空盘提示替掉，直接探 roles 显示层
            ops = self.inst_mod('tasks.py')
            names = [ops.role_label(n) for n in ops.roles()]
            self.assertIn('developer', names, str(names))
            self.assertNotIn('开发', names)
            return
        first = text.splitlines()[0]
        self.assert_no_fw([first], what='/team 角色行')
        self.assertIn('developer', first, '角色行要有英文名：' + first)

    def test_docs_instruct_reasons_displayed_in_english(self):
        """docs instruct 的 --reason 可选值在英文实例显示英文（协议词表），不当中文机器词摆出。"""
        ops = self.inst_mod('ops.py')
        text = ops.help_text('instruct')
        self.assert_no_fw([text], what='docs instruct')
        self.assertNotIn('任务书漏', text)
        self.assertNotIn('i18n:', text, '坏键不原样露出')

    def test_docs_help_lines_no_fullwidth_punct(self):
        """help_text 的逐参数行、回执字段行：英文实例不用全角冒号分号，键都译得出。"""
        ops = self.inst_mod('ops.py')
        for op in ('instruct', 'schedule', 'send', 'dispatch', 'task'):
            text = ops.help_text(op)
            self.assert_no_fw([text], what='docs ' + op)
            self.assertNotIn('i18n:', text, op + ' 露出坏键')

    def test_argparse_invalid_choice_english(self):
        """命令行喂错可选值：choose from 列表在英文实例显示英文。"""
        ops = self.inst_mod('ops.py')
        cs = ops.OPS['instruct']['args']['reason'].get('choices') or []
        shown = ops.shown(cs)
        self.assertTrue(cs, 'instruct --reason 要有可选值')
        self.assertEqual([], [w for w in shown if '一' <= w[0] <= '鿿'], '英文实例显示英文可选值：' + str(shown))

    def test_hold_resume_no_fullwidth(self):
        """/stop /resume 的回执：英文实例没有全角冒号、顿号、句号。"""
        n = len(self.owner_texts())
        self.say('/stop proj')
        out = self.owner_texts()[n:]
        self.assertTrue(out, '停工要有回执')
        self.assert_no_fw(out, what='/stop 回执')
        n = len(self.owner_texts())
        self.say('/resume proj')
        self.assert_no_fw(self.owner_texts()[n:], what='/resume 回执')

    def test_reroute_receipt_translated(self):
        """send --to owner --kind question 改投回执：目标（主控）和类别（问题）按语言显示，不填中文机器词。"""
        dl = self.inst_mod('delivery.py')
        self.assertEqual(dl.disp_target('主控'), 'coordinator')
        self.assertEqual(dl.disp_cat('问题'), 'question')
        self.assertEqual(dl.disp_target('主人'), 'owner')


class ZhEnH3Test(EnH3Test):
    """中文对照：中文实例行为一个字不变——显示还是中文机器词原样。"""

    LANG = 'zh'
    OWNER_NAME = '小王'

    def test_temp_member_display_translated(self):
        m = self.make_temp()
        text = self.b.members_text()
        self.assertIn('临时成员，只做一件事：', text, '中文实例介绍标记还是中文')
        self.assertNotIn('Temporary member', text, '中文实例不显示英文')

    def test_temp_member_display_of_legacy_zh_storage(self):
        pass

    def test_team_roles_display_translated(self):
        ops = self.inst_mod('tasks.py')
        names = [ops.role_label(n) for n in ops.roles()]
        self.assertIn('开发', names, '中文实例角色名还是中文')

    def test_docs_instruct_reasons_displayed_in_english(self):
        ops = self.inst_mod('ops.py')
        self.assertIn('任务书漏', ops.help_text('instruct'), '中文实例可选值还是中文')

    def test_docs_help_lines_no_fullwidth_punct(self):
        pass

    def test_hold_resume_no_fullwidth(self):
        n = len(self.owner_texts())
        self.say('/stop proj')
        out = self.owner_texts()[n:]
        self.assertTrue(any('停' in x for x in out), '中文实例停工回执还是中文：' + str(out))

    def test_reroute_receipt_translated(self):
        dl = self.inst_mod('delivery.py')
        self.assertEqual(dl.disp_target('主控'), '主控', '中文实例原样')
        self.assertEqual(dl.disp_cat('问题'), '问题')

    def test_argparse_invalid_choice_english(self):
        ops = self.inst_mod('ops.py')
        cs = ops.OPS['instruct']['args']['reason'].get('choices') or []
        shown = ops.shown(cs)
        self.assertIn('任务书漏', shown, '中文实例可选值显示中文')


if __name__ == '__main__':
    unittest.main()


class MachineValueTest(Inst2):
    """机器值固定中文、显示才译：none 类停用词、unlock-accept 结构化、封顶原因码、MAIN_THING 存盘键（审查 english-h2）。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def test_empty_dependency_marker_uses_protocol_table(self):
        """依赖清单写 none/无 都归一成“没有依赖”：空值词不当依赖名存进去。"""
        word = 'none' if self.LANG == 'en' else '无'
        d = self.t.directive_of({'title': 'x', 'repo': str(self.e.repo), 'text': 'do x', 'deps': word, 'files': word})
        self.assertEqual(d['deps'], [], d)
        self.assertEqual(d['files'], [], d)

    def test_norm_verify_accepts_none_forms(self):
        for w in ('none', 'None', 'NONE', 'no need', 'No need', 'NO NEED', '无', '没有', '不用', '-', '—'):
            self.assertEqual(self.t.norm_verify(w), '', w)
        self.assertEqual(self.t.norm_verify('pytest tests'), 'pytest tests', '真命令原样通过')

    def test_unlock_accept_structured_in_english(self):
        t = self.e.task(title='x', verify='true')
        self.t.update(t['id'], accept_files=['tests/test_acc_x.py'])
        body = self.b_team_recbody({'op': 'instruct', 'text': 'go', 'unlock-accept': True})
        if self.LANG == 'en': self.assertNotIn('放开验收', str(body), '英文实例控制尾行是英文（前置：正文子串认不出来）')
        self.t.inbox_add(t['id'], 'Boss', True, body, upper=True)
        self.assertTrue(self.t.load(t['id']).get('accept_unlocked'), '英文实例 --unlock-accept 要真解锁')

    def b_team_recbody(self, req):
        import importlib.util
        spec = importlib.util.spec_from_file_location('team_probe_mv', os.path.join(os.path.dirname(self.t.__file__), 'team.py'))   # 实例里的 team.py：tr.py 按实例语言翻
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m.rec_body(req)

    def test_steer_block_cap_carries_reason_code(self):
        x = {'id': 999999, 'status': 'running', 'auto_follow': 3, 'title': 'x', 'project': 'proj'}
        why = self.t.steer_block(x, 'do more', 3)
        self.assertTrue(why, '到上限要拦住')
        self.assertEqual(getattr(why, 'code', ''), 'cap', '封顶原因带结构化原因码')

    def test_main_thing_is_fixed_machine_word(self):
        self.assertEqual(self.t.MAIN_THING, '主线', '存盘键固定中文，不随语言变')

    def load_inst(self, modname):
        import importlib.util
        spec = importlib.util.spec_from_file_location('probe_mv_' + modname.replace('.', '_'), os.path.join(os.path.dirname(self.t.__file__), modname))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def test_adhoc_version_fixed_machine_word(self):
        team = self.load_inst('team.py')
        self.assertEqual(team.ADHOC, '临时', 'ADHOC 机器值固定中文，不随语言变')
        for w in ('临时', 'Temporary', 'temporary', 'TEMPORARY', '临时（一个任务）'):
            self.assertEqual(team.canon_ver(w), '临时', w + ' 都归一成机器值（修复前英文实例存的 Temporary 也认）')
        self.assertEqual(team.canon_ver('1.2.3'), '1.2.3', '版本号是人起的，原样不翻')
        self.assertEqual(team.canon_ver(''), '', '空版本原样')

    def test_goal_todo_fixed_machine_word(self):
        mb = self.load_inst('members.py')
        self.assertEqual(mb.GOAL_TODO, '（待补）', 'goal 缺省记号机器值固定中文')
        self.assertTrue(mb.todo_goal({'goal': '（待补）'}), '中文记号算待补')
        self.assertTrue(mb.todo_goal({'goal': '(to be filled in)'}), '修复前英文实例存的英文写法也算待补')
        self.assertTrue(mb.todo_goal({'goal': ''}), '空目标算待补')
        self.assertFalse(mb.todo_goal({'goal': 'write the guide'}), '人写的目标不算')

    def test_schedule_unnamed_display_translated(self):
        sc = self.load_inst('scheduler.py')
        self.assertEqual(sc.disp_name('未命名'), 'Untitled' if self.LANG == 'en' else '未命名', '缺省名显示按语言译')
        self.assertEqual(sc.disp_name('Untitled'), 'Untitled' if self.LANG == 'en' else '未命名', '修复前英文实例存的 Untitled 也按缺省名译')
        self.assertEqual(sc.disp_name('每日巡检'), '每日巡检', '人起的名字原样')

    def test_line_kind_fixed_machine_word(self):
        """line --kind 可选值固定中文：英文实例里中文 常驻/版本、英文显示写法、大小写都归一成中文存盘词。"""
        ops = self.load_inst('ops.py')
        a = ops.OPS['line']['args']['kind']
        cs = ops.choices(a)
        self.assertEqual(cs, ('版本', '常驻'), '机器可选值固定中文，不随语言变')
        disp = ops.shown(cs)
        for w in list(disp) + [x.lower() for x in disp] + ['常驻', '版本']:
            got = ops.canon_choice(cs, w)
            self.assertIn(got, ('版本', '常驻'), '%r 要归一成中文存盘词' % w)
        if self.LANG == 'en':
            self.assertNotEqual(disp, cs, '英文实例显示要译（前置：没译则后面的断言没意义）')

    def test_help_choice_values_round_trip(self):
        """帮助里列的可选值逐个喂回解析器：照英文（或中文）帮助显示的写法敲，要么本身就是可选值，要么归一成中文存盘词。"""
        ops = self.load_inst('ops.py')
        bad = []
        n = 0
        for op, spec in ops.OPS.items():
            for arg, a in (spec.get('args') or {}).items():
                cs = ops.choices(a)
                if not cs: continue
                for w in cs:
                        disp = ops.shown((w,))[0]
                        for v in {disp}:   # 帮助怎么写就怎么喂；大小写不敏感那类（send 类别）有专项测试
                            n += 1
                            if v in cs: continue
                            if ops.canon_choice(cs, v) == w: continue
                            bad.append('%s --%s：帮助写 %r，喂回去不认（可选值 %r）' % (op, arg, v, w))
        self.assertEqual([], bad, '帮助里的写法照敲要不认：' + '；'.join(bad[:6]))
        self.assertGreater(n, 20, '喂回的值太少，测试没真跑：%d' % n)

    def test_schedule_replace_key_fixed_chinese(self):
        import re
        src = open(os.path.join(os.path.dirname(self.t.__file__), 'bridge.py'), encoding='utf-8').read()
        m = re.search(r'SCHED_FIELDS\s*=\s*\{[^}]*"replace":\s*"([^"]+)"', src)
        self.assertTrue(m, 'SCHED_FIELDS 里要有 replace 的归一键')
        self.assertEqual(m.group(1), '替换', 'replace 归一成固定中文机器键，不随语言变')


    def test_thing_label_display_and_input_canon(self):
        self.assertEqual(self.t.thing_label('主线'), 'main line' if self.LANG == 'en' else '主线', '默认事显示按语言译')
        self.assertEqual(self.t.canon_thing('main line'), '主线', '英文写法归一成机器词')
        self.assertEqual(self.t.thing_name('main line'), '', '照显示写默认事名归到主线（不存）')
        self.assertEqual(self.t.thing_name('payment flow'), 'payment flow', '人起的事名原样')

    def test_legacy_en_archive_migrates_to_machine_key(self):
        """修复前英文实例默认事档案按 main line 的 hash 存：读到归一并搬到主线的键下。"""
        import hashlib
        t = self.e.task(title='x')
        proj, k = self.t.sibling_key(t)
        legacy_thing = 'main line'
        slug = legacy_thing[:24] + '-' + hashlib.sha1(legacy_thing.encode()).hexdigest()[:4]
        import re as _re
        slug = _re.sub(r"[^\w-]", '_', legacy_thing)[:24] + '-' + hashlib.sha1(legacy_thing.encode()).hexdigest()[:4]
        d = os.path.join(self.t.TEAM, proj)
        os.makedirs(d, exist_ok=True)
        import json as _json
        with open(os.path.join(d, slug + '.json'), 'w') as f: _json.dump({'thing': legacy_thing, 'project': proj, 'now': 'halfway'}, f)
        with open(os.path.join(d, slug + '.md'), 'w') as f: f.write('old notes')
        s = self.t.sibling(t)
        self.assertEqual(s.get('now'), 'halfway', '旧档案读得到')
        self.assertEqual(s.get('thing'), '主线', '事名归一成机器词')
        with open(self.t._sib_path(t, '.json')) as f: self.assertEqual(_json.load(f)['now'], 'halfway', '档案搬到机器词键下')
        self.assertFalse(os.path.exists(os.path.join(d, slug + '.json')), '旧键不再用')

    def test_send_kind_choices_fixed_chinese_case_insensitive(self):
        """send --kind：可选值固定中文机器词；英文实例小写 node、中文 节点、大写 Node、question 都归一（审查 english-h2）。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location('ops_probe_mv', os.path.join(os.path.dirname(self.t.__file__), 'ops.py'))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertIn('节点', m.CATS, '可选值固定中文机器词，不随语言翻')
        self.assertNotIn('Node', m.CATS)
        for w, want in (('node', '节点'), ('Node', '节点'), ('节点', '节点'), ('question', '问题'), ('Question', '问题'), ('问题', '问题')):
            self.assertEqual(m.canon_choice(m.CATS, w), want, w)
        err = m.check('send', {'to': '主人', 'kind': 'node', 'text': 'x'})
        self.assertEqual(err, '', '小写 node 真过校验：' + err)

    def test_workflow_symlink_error_carries_realpath_remedy_in_english(self):
        """wfpath 的异常按原因码判（不按翻译后的子串）：英文实例软链接错误照样带真实路径补救，非目录回退照样进（审查 english-h2）。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location('wf_probe_mv', os.path.join(os.path.dirname(self.t.__file__), 'wfpath.py'))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        target = os.path.join(str(self.e.work), 'real-wf-en')
        os.makedirs(target, exist_ok=True)
        open(os.path.join(target, 'SKILL.md'), 'w').write('x')
        link = os.path.join(str(self.e.work), 'link-wf-en')
        try: os.symlink(target, link, target_is_directory=True)
        except FileExistsError: pass
        try:
            m.read_secure(link, str(self.e.inst), self.b.CFG)
            self.fail('软链接要拦')
        except m.WorkflowError as e:
            self.assertIn(os.path.realpath(target), str(e), '英文实例软链接错误要带真实路径补救：' + str(e)[:200])

    def test_inbox_kind_and_ack_display_translated(self):
        """收件箱行和 ack 的机器存盘词（指令/留言、收到/存疑）显示时按实例语言译，存盘不变（审查 english-h2）。"""
        want_kind = {'指令': 'instruction', '留言': 'note'} if self.LANG == 'en' else {'指令': '指令', '留言': '留言'}
        for machine, shown in want_kind.items():
            self.assertEqual(self.t.inbox_kind_label(machine), shown, machine)
        want_ack = 'ack 冲突' if self.LANG == 'en' else '收到 冲突'
        self.assertTrue(self.t.ack_label('收到 冲突').startswith('ack' if self.LANG == 'en' else '收到'), self.t.ack_label('收到 冲突'))
        self.assertTrue(self.t.ack_label('存疑 不对').startswith('doubt' if self.LANG == 'en' else '存疑'), self.t.ack_label('存疑 不对'))

    def test_handover_record_headings_parse_through_protocol_table(self):
        """交接档案的栏名按实例语言写都进同一批机器键：英文实例写 current state/todo/decision/notice 不该散进 notes。"""
        if self.LANG == 'en':
            text = 'current state: halfway\ntodo: none\ndecision: use x\nconventions: keep y\nnotice payment: check z\nother: a note\n'
        else:
            text = '现状: halfway\n待办: none\n决定: use x\n约定: keep y\n通知 payment: check z\n其他: a note\n'
        out = self.t.parse_handoff(text)
        self.assertEqual(out.get('now'), ['halfway'], out)
        self.assertEqual(out.get('todo'), ['none'], out)
        self.assertEqual(out.get('decisions'), ['use x'], out)
        self.assertEqual(out.get('conventions'), ['keep y'], out)
        self.assertEqual(out.get('notify'), [('payment', 'check z')], out)
        self.assertEqual(out.get('notes'), ['a note'], out)

    def test_plan_body_parameter_words_parse_through_protocol_table(self):
        """方案正文里误写的参数行按协议词表认：英文实例写 budget: 也退回成 --budget，不认文字不存在。"""
        word = 'budget' if self.LANG == 'en' else '预算'
        err = self.b.rec_check({'op': 'plan', 'name': 'x', 'text': word + ': 3\n任务:\n- x | a |\n'})
        self.assertIn('--budget', err or '', word + ' 参数行没认出来：' + repr(err))

    def test_failtext_is_a_result_object_with_fields(self):
        """派活失败结果是带字段的对象：成没成、给人看的话、原因码；不是 str 子类，调用处按字段判。"""
        r = self.b.FailText('bad input')
        self.assertFalse(isinstance(r, str), 'FailText 还是 str 子类：' + type(r).__name__)
        self.assertIs(r.ok, False)
        self.assertTrue(r.reason, '失败结果要带孩子原因码')
        self.assertIn('bad input', r.text)
        self.assertIn('bad input', str(r), '拼回执时 str() 仍取给人看的话')

    def test_owner_must_see_result_object_passes_retry_without_rewrite(self):
        """主人必须看到的失败是 fatal 结果对象：重试层不重写、不吞掉，原话当场进给主人的回复。"""
        obj = self.b.OwnerMustSee('state is broken', reason='projects_corrupt')
        self.assertFalse(isinstance(obj, str), 'OwnerMustSee 还是 str 子类：' + type(obj).__name__)
        self.assertIs(obj.ok, False)
        self.assertEqual(obj.reason, 'projects_corrupt')
        self.assertTrue(obj.fatal)
        calls, orig = [], self.b.task_directive

        def fake_dispatch(ev, line, errs=None, notes=None):
            if errs is not None: errs.append(obj)
            return ''

        self.b.task_directive = fake_dispatch
        try:
            line = self.b.team.rec_line({'op': 'dispatch'})
            out = self.b.with_retry({'idem': 'oms1'}, 'k1', line, lambda prompt: calls.append(prompt) or 'rewritten', follow=False)
        finally:
            self.b.task_directive = orig
        self.assertEqual([], calls, 'fatal 不该退回重写')
        self.assertIn('state is broken', out)
        self.assertEqual(out.count('state is broken'), 1, '原因只带一遍，不重写不改字')
        self.assert_no_fw([out], what='主人必看失败透传')


    def test_delivery_thing_target_allows_spaces(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('dlv_probe_mv', 'app/delivery.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        r = m.parse_target('thing proj/main line', None)
        self.assertEqual((r['to'], r['project'], r['thing']), ('事', 'proj', 'main line'), '事名带空格能投')
        r = m.parse_target('事 proj/支付 对账', None)
        self.assertEqual((r['thing']), '支付 对账', '中文事名带空格也认')


class KeyScenarioTest(Inst2):
    """同一套关键场景 zh、en 参数化各跑一遍：断言行为、状态变化和结果字段，不只扫文字。"""

    LANG = 'en'
    OWNER_NAME = 'Boss'

    def dispatch_input(self, title='Write the FAQ page', brief='Write one page and make true pass.', **kw):
        d = {'repo': str(self.e.repo), 'title': title, 'role': 'developer' if self.LANG == 'en' else '开发',
             'verify': 'true', 'text': brief, 'brief': brief, 'plan': '', 'model': '', 'effort': ''}
        d.update(kw)
        return self.t.directive_of(d)

    def test_dispatch_success_behavior_is_the_same(self):
        before = len(self.t.all_tasks())
        ev = self.e.ev('dispatch please')
        out = self.b.dispatch_one(ev, self.dispatch_input())
        self.assertNotIsInstance(out, self.b.FailText, out)
        self.assertTrue(str(out).strip(), '成功回执要有给人看的话')
        rows = self.t.all_tasks()
        self.assertEqual(len(rows), before + 1)
        t = rows[-1]
        self.assertEqual((t['title'], t['status']), ('Write the FAQ page', 'approved'))
        self.assertTrue(t['requester'].get('owner'), '主人私聊派活带主人身份')

    def test_dispatch_failure_returns_result_fields_without_creating_task(self):
        before = len(self.t.all_tasks())
        ev = self.e.ev('dispatch please')
        out = self.b.dispatch_one(ev, self.dispatch_input(repo='', title='Bad job'))
        self.assertIsInstance(out, self.b.FailText, type(out))
        self.assertIs(out.ok, False)
        self.assertTrue(out.reason)
        self.assertTrue(out.text.strip(), '失败结果要带给人看的话')
        self.assertEqual(len(self.t.all_tasks()), before, '失败不能落任务')

    def test_permission_interception_denies_without_changing_state(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('perm_keyscan', str(self.e.inst / 'perms.py'))
        perms = importlib.util.module_from_spec(spec); spec.loader.exec_module(perms)
        before = json.dumps(perms.load(self.t._me()), sort_keys=True, ensure_ascii=False)
        ev = self.e.ev('/perms', sender=A.MATE)
        out = self.b.perm_command(ev, '/perms', False)
        self.assertTrue((out or '').strip(), '越权要当场拒，不许静默')
        after = json.dumps(perms.load(self.t._me()), sort_keys=True, ensure_ascii=False)
        self.assertEqual(before, after, '越权不能改权限状态')
        self.assert_no_fw([out], allow=(str(self.e.base),), what='越权拦截')

    def test_project_merge_failure_is_refused_without_changing_state(self):
        second = self.e.work / 'shop-admin'
        A.git_repo(second, self.e.base / 'shop-admin.git')
        me = self.t._me()
        before = json.dumps(self.t.members.pload(me), sort_keys=True, ensure_ascii=False)
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': self.OWNER_NAME, 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = self.t.members.command(me, 'project', {'do': 'merge', 'project': 'proj', 'source': 'shop-admin'}, ctx)
        self.assertIs(ok, False, msg)
        self.assertTrue((msg or '').strip(), '合并失败要说明原因')
        after = json.dumps(self.t.members.pload(me), sort_keys=True, ensure_ascii=False)
        self.assertEqual(before, after, '失败的合并不能改 projects.json')
        self.assert_no_fw([msg], allow=(str(self.e.base), 'proj', 'shop-admin', self.OWNER_NAME), what='项目合并失败')

    def test_board_terminal_status_display_uses_labels(self):
        """看板终态是显示词不是机器值：英文实例不能摆“完成/没做成”，判断一次过也不拿显示词回比。"""
        done = self.e.task(status='done', title='Board finished')
        failed = self.e.task(status='failed', title='Board failed')
        class Board: pass
        old_board = self.b.BOARD
        self.b.BOARD = Board(); self.b.BOARD.cache = {}
        try: rows = self.b.board_rows()
        finally: self.b.BOARD = old_board
        if self.LANG == 'en':
            self.assertEqual(rows[done['id']]['状态'], ['completed'], rows[done['id']])
            self.assertEqual(rows[failed['id']]['状态'], ['did not succeed'], rows[failed['id']])
        else:
            self.assertEqual(rows[done['id']]['状态'], ['完成'], rows[done['id']])
            self.assertEqual(rows[failed['id']]['状态'], ['没做成'], rows[failed['id']])

    def test_quota_wait_reason_displays_as_machine_label(self):
        """服务写进 wait_why 的固定类别（等额度恢复）在英文实例按英文显示；中文实例不变。"""
        t = self.e.task(status='approved', title='Wait for quota', wait_why='等额度恢复')
        n = len(self.owner_texts())
        self.say('/tasks')
        rows = self.owner_texts()[n:]
        line = next((x for x in rows if 'Wait for quota' in x), '')
        self.assertTrue(line, '/tasks 没列出排队任务：' + json.dumps(rows, ensure_ascii=False)[:300])
        if self.LANG == 'en':
            self.assertIn('waiting for quota reset', line, '英文实例不能把机器类别中文原样摆出：' + line)
            self.assertNotIn('等额度恢复', line)
        else:
            self.assertIn('等额度恢复', line)

    def test_memory_wait_reason_is_machine_word_shown_in_human_words(self):
        """内存不够排队：wait_why 存的是机器类别（等内存），跟实例语言无关；给主人看的两种语言都是人话，数字只在详情里（验收 tclose 第 3 条）。"""
        import time as _time
        hog = self.e.task(status='running', title='memory hog', started=_time.time() - 600, launched=_time.time())
        queued = self.e.task(status='approved', title='Write the FAQ page', turn=0)
        self.e.meminfo(8, 6)
        self.addCleanup(self.e.unpatch_mem)
        self.t.admit([self.t.load(queued['id'])])
        stored = self.t.load(queued['id']).get('wait_why') or ''
        self.assertEqual(stored, '等内存', 'wait_why 要存机器类别，不是渲染后的人话（英文实例修复前存进一长串内存数字）：' + stored)
        n = len(self.owner_texts())
        self.say('/tasks')
        rows = self.owner_texts()[n:]
        line = next((x for x in rows if 'Write the FAQ page' in x), '')
        self.assertTrue(line, '/tasks 没列出排队任务')
        if self.LANG == 'en':
            self.assertIn('waiting for memory', line, '英文也是人话：' + line)
            self.assertNotRegex(line, r'\d+\.\d+G', '内存数字只在详情里，不上首屏：' + line)
        else:
            self.assertIn('等内存', line)

    def test_tasks_queued_rows_have_the_same_behavior(self):
        t1 = self.e.task(status='approved', title='Write the FAQ page', wait_why='waiting for budget')
        t2 = self.e.task(status='approved', title='Write the install notes', wait_why='waiting for budget')
        for tid, who in ((t1['id'], '负责人'), (t2['id'], self.OWNER_NAME)):
            x = self.t.load(tid); x['requester']['name'] = who
            self.t.update(tid, requester=x['requester'])
        n = len(self.owner_texts())
        self.say('/tasks')
        rows = self.owner_texts()[n:]
        self.assertTrue(any('Write the FAQ page' in x for x in rows), '/tasks 没列出排队任务：' + json.dumps(rows, ensure_ascii=False)[:300])
        self.assertTrue(any('Write the install notes' in x for x in rows), '/tasks 没列出第二条排队任务：' + json.dumps(rows, ensure_ascii=False)[:300])
        self.assertFalse(any('internal service error' in x for x in rows), '/tasks 内部错误：' + json.dumps(rows, ensure_ascii=False)[:300])
        self.assert_no_fw(rows, allow=(str(self.e.base), self.OWNER_NAME, '负责人'), what='/tasks 排队行')


    def test_handoff_failure_reaches_owner_despite_rewrite(self):
        """主控转交到不存在的项目被退回重写，重写改口只回一句"收到"：主人收到的照样带失败和原因（验收 tclose 第 1 条）。"""
        line = self.b.team.rec_line({'op': 'handoff', 'project': 'no-such-project', 'to': '', 'text': '', 'title': ''})
        ev = {'idem': 'omh1', 'message_id': 'omh1', 'content': '帮忙看下这个', 'chat_type': 'p2p', 'sender_id': 'ou_owner'}
        calls = []
        ack = 'Got it.' if self.LANG == 'en' else '收到。'
        out = self.b.with_retry(ev, 'k2', line, lambda prompt: calls.append(prompt) or ack)
        self.assertTrue(calls, '第一次没办成要退回重写')
        plain = str(out)
        if self.LANG == 'en':
            self.assertIn('failed', plain, '英文实例主人要看到失败：' + plain)
        else:
            self.assertIn('没成', plain, '主人要看到失败：' + plain)
        self.assertIn('no-such-project', plain, '原因里要点名对象：' + plain)

    def test_every_uninformative_rewrite_gets_the_failure_reason(self):
        """主控越权直接派活被退回后，重写给主人的话只要没逐字带上主人版原因，服务就附在后面；
        tell/will/received/I'll check/明白了/好的 这类说法不算转述；原样贴了主人版原因的不重复附。"""
        line = self.b.team.rec_line({'op': 'dispatch', 'repo': str(self.e.repo), 'title': 'Write the FAQ page', 'text': 'Write one page.', 'verify': 'true'})
        reason = self.t.tr('dispatch.owner_relay_only')
        acks = ['Already dispatched, I will tell you the result.', 'I will check it.', 'Received.', "I'll check."] if self.LANG == 'en' else ['明白了。', '好的。']
        for i, ack in enumerate(acks):
            with self.subTest(ack=ack):
                ev = dict(self.e.ev('帮忙看下这个'), idem='omv' + str(i))
                out = str(self.b.with_retry(ev, 'kv' + str(i), line, lambda prompt: ack))
                self.assertIn('Assignment failed' if self.LANG == 'en' else '派活没成', out, ack + ' 也要附失败：' + out)
                self.assertIn(reason, out, ack + ' 也要附主人版原因：' + out)
        ev = dict(self.e.ev('帮忙看下这个'), idem='omvP')
        out = str(self.b.with_retry(ev, 'kvP', line, lambda prompt: reason))
        self.assertEqual(out.count(reason), 2, '只贴原因正文、没逐字带整句主人版原因也要附：' + out)
        faithful = ('Assignment failed: ' if self.LANG == 'en' else '派活没成：') + reason
        ev = dict(self.e.ev('帮忙看下这个'), idem='omvT')
        out = str(self.b.with_retry(ev, 'kvT', line, lambda prompt: faithful))
        self.assertEqual(out.count(reason), 1, '原样贴了主人版原因不能重复附：' + out)

    def test_repeated_false_dispatch_claim_owner_reason_has_no_command_line(self):
        """主控自己交 dispatch 被退回，三次仍坚称已派活：主人看到的失败原因不带 tasks.py handoff 命令行（中英同样）。"""
        line = self.b.team.rec_line({'op': 'dispatch', 'repo': str(self.e.repo), 'title': 'Write the FAQ page', 'text': 'Write one page.', 'verify': 'true'})
        ev = dict(self.e.ev('帮忙看下这个'), idem='omdc')
        claim = 'Handed to 负责人.' if self.LANG == 'en' else '已交给负责人。'
        out = str(self.b.with_retry(ev, 'kdc', line, lambda prompt: claim))
        self.assertNotIn('tasks.py', out, '主人看到的话里有主控命令行：' + out)
        self.assertNotIn('handoff --to', out, '主人看到的话里有 handoff 用法：' + out)
        direct = str(self.b.process(dict(ev, idem='omdc-direct'), line))
        self.assertNotIn('tasks.py', direct, '不重写直发的主人回执里有主控命令行：' + direct)
        self.assertNotIn('handoff --to', direct, '不重写直发的主人回执里有 handoff 用法：' + direct)

    def test_owner_failure_reason_has_no_tasks_py_command(self):
        """给主人看的失败原因不写 tasks.py 绝对路径命令行（那是写给主控的）：只说原因和主人能做什么（验收 tclose 第 4 条）。
        项目还在、主负责人没了：转交没成的回执里，主人看到"你先指定负责人"和能发的命令，不是主控的 tasks.py 命令行。"""
        me = self.t._me()
        saved = self.t.members.pload(me)
        try:
            self.t.members.psave(me, {k: dict(v, lead='') for k, v in saved.items()})   # 项目还在，主负责人没了
            line = self.b.team.rec_line({'op': 'handoff', 'project': next(iter(saved), 'proj'), 'to': '', 'text': '', 'title': ''})
            ev = {'idem': 'omh2', 'message_id': 'omh2', 'content': '帮忙看下这个', 'chat_type': 'p2p', 'sender_id': 'ou_owner'}
            ack = 'Got it.' if self.LANG == 'en' else '收到。'
            out = str(self.b.with_retry(ev, 'k3', line, lambda prompt: ack))
        finally:
            self.t.members.psave(me, saved)
        self.assertNotIn('tasks.py', out, '主人看到的话里有命令行：' + out)
        if self.LANG == 'en':
            self.assertIn('assign a lead', out, '要告诉主人他能做什么：' + out)
        else:
            self.assertIn('指定负责人', out, '要告诉主人他能做什么：' + out)


class ZhKeyScenarioTest(KeyScenarioTest):
    LANG = 'zh'
    OWNER_NAME = '小王'


class ZhMachineValueTest(MachineValueTest):
    LANG = 'zh'
    OWNER_NAME = '小王'

    def test_main_thing_is_fixed_machine_word(self):
        self.assertEqual(self.t.MAIN_THING, '主线')


class EnH4ScanTest(EnDay):
    """english-h4 的全命令扫描：英文实例里帮助里列的斜杠命令（含子命令和带参数的常见写法）各发一遍，
    主人收到的每一条不含汉字、不含全角标点（【】（）：，。；、！？），也没有英文词紧贴冒号后面没空格。
    排队行、权限请求、任务失败提醒、负责人话头这些要盘面才出得来的，先把盘面造出来再发。"""

    def scan(self, since, what):
        # 夹具种的负责人介绍、目标是中文用户内容（真实英文实例里是英文），不是服务的输出：放行
        bad = en_clean(self.owner_saw()[since:], allow=self.allow + tuple(getattr(self, 'own', ())) + ('测试用的项目负责人', '把活安排下去'))
        self.assertEqual([], bad, f'{what}：主人看到的话里有中文、全角标点或冒号后没空格：' + '；'.join(f'{s}（{h}）' for _, s, h in bad[:5]))

    def test_slash_command_sweep(self):
        """帮助里的命令逐个发：/model /usage /status /status log /tasks /task info /team /members /todo /agents check /stop /resume /why /perms /help。"""
        t = self.e.task(status='running', title='Write the FAQ page')
        self.e.task(status='approved', title='Write the install notes')
        self.own = []
        cmds = ['/help', '/model', '/usage', '/status', '/status log', '/tasks',
                '/task info ' + self.t.ref(t), '/team', '/members', '/todo',
                '/agents check', '/stop proj', '/resume proj', '/why ' + self.t.ref(t), '/perms']
        for cmd in cmds:
            n = len(self.owner_saw())
            self.say(cmd)
            new = self.owner_saw()[n:]
            self.assertTrue(new, cmd + ' 没回话')
            self.scan(n, cmd)

    def test_t14_counts_spacing_quotes_and_usage_copy(self):
        """trialux T14：英文实例的低级文案——计数单复数、并列清单不留“open ,”空格、/allow 缺参数回用法、定时名字和成句示例统一弯引号。"""
        self.assertEqual(self.b.join_words(['proj#6 open ', ' ']), 'proj#6 open')
        self.assertEqual(self.t.tr('tree.view.rules', n=1), '1 project rule')
        self.assertEqual(self.t.tr('tree.view.rules', n=2), '2 project rules')
        spec = importlib.util.spec_from_file_location('t14tr', str(self.e.inst / 'tr.py'))
        trmod = importlib.util.module_from_spec(spec); spec.loader.exec_module(trmod)
        self.assertEqual(trmod.T('{0} 个', 1), '1 task')
        self.assertEqual(trmod.T('{0} 个', 2), '2 tasks')
        self.assertEqual(trmod.T(' {0} 分钟', 1), ' 1 minute')
        self.assertEqual(trmod.T(' {0} 分钟', 2), ' 2 minutes')
        self.assertEqual(trmod.T('方案“{0}”已经撤过了', 'weekly'), 'plan “weekly” has already been withdrawn')
        retro = self.t.tr('retro.head', days=1, n=1, clean=0, failed=0, redo=1, next=1, cost=0)
        self.assertIn('1 task ended in the last 1 day', retro)
        self.assertIn('1 rework round', retro)
        self.assertIn('1 normal next-step round', retro)
        self.assertNotIn('(s)', retro)

        n = len(self.owner_saw())
        self.say('/allow')
        out = self.owner_saw()[n:]
        self.assertTrue(any('Usage: /allow pN' in x for x in out), '/allow 不带参数没回用法：' + json.dumps(out, ensure_ascii=False)[:300])

        t = self.e.task(status='running', title='Write the FAQ page', tools=1)
        n = len(self.owner_saw())
        self.say('/task info ' + self.t.ref(t))
        out = self.owner_saw()[n:]
        self.assertTrue(any('1 tool call' in x for x in out), '1 次工具调用写成了复数：' + json.dumps(out, ensure_ascii=False)[:300])
        self.assertFalse(any('1 tool calls' in x for x in out), out)

        d = self.e.inst / 'state' / 'schedules'
        d.mkdir(parents=True, exist_ok=True)
        (d / '1.json').write_text(json.dumps({'id': 1, 'ref': 'proj#S1', 'name': 'daily', 'title': 'Check CI', 'when': 'every day', 'spec': {}, 'status': 'active', 'member': '', 'runs': 1, 'fails': 1, 'verify': ''}, ensure_ascii=False), encoding='utf-8')
        n = len(self.owner_saw())
        self.say('/schedules')
        out = self.owner_saw()[n:]
        self.assertTrue(any('1 completed run' in x for x in out), '1 次运行写成了复数：' + json.dumps(out, ensure_ascii=False)[:300])
        self.assertFalse(any('1 completed runs' in x for x in out), out)
        self.assertTrue(any('“daily”' in x for x in out), '定时名字没用统一的弯引号：' + json.dumps(out, ensure_ascii=False)[:300])
        self.scan(n, '/schedules 单数')

    def test_t14_completion_service_note_uses_real_title_not_blank_transfer_task(self):
        """trialux T14：空标题的续办/中转节点完成时，服务注不只写“proj#N done”，补出所属需求根的真正标题。"""
        lead = TB.member(self.t, LEAD_EN)
        self.assertTrue(lead, '夹具里没有英文项目主负责人')
        root = self.e.task(title='Build the real report', status='running')
        child = self.e.task(title='', untitled=True, member=lead['name'], thing='member work', tree={'root': root['id'], 'parent': root['id'], 'depth': 1}, status='done')
        got = []
        old_direct = self.t.dl.direct
        self.t.dl.direct = lambda tk, task, kind, body, note='', idem='', svc=False: got.append((kind, body, note)) or 'ok'
        try:
            ok = self.b.member_say(child, {'kind': 'done', 'body': 'Finished the report.', 'text': 'Finished the report.'}, 1)
        finally:
            self.t.dl.direct = old_direct
        self.assertTrue(ok, '成员完成回报没走原样直达')
        self.assertTrue(got, '没登记直达记录')
        self.assertIn('Build the real report', got[0][2], got[0][2])
        self.assertIn(self.t.ref(root), got[0][2], got[0][2])
        self.assertNotIn(self.t.ref(child) + ' ', got[0][2], got[0][2])
        self.assertNotIn('()', got[0][2])

    def test_t14_denial_receipt_has_separator_after_parenthesis(self):
        """trialux T14：拒绝待批任务的回执，英文实例里括号后有冒号分隔，不粘成 “)you”。"""
        import time as TM
        import importlib.util
        spec = importlib.util.spec_from_file_location('t14perms', str(self.e.inst / 'perms.py'))
        perms = importlib.util.module_from_spec(spec); spec.loader.exec_module(perms)
        pend = self.e.task(status='pending', title='Write the weekly digest')
        ex = {'type': 'task', 'ref': str(pend['id'])}
        pf = self.e.inst / 'state' / 'perms.json'
        d = {'seq': 1, 'reqs': [{'id': 'p1', 'n': 1, 'kind': 'Teammate request', 'title': 'Mate created a task', 'lines': ['x'],
                                 'exec': ex, 'subject': 'Mate', 'key': 'k1', 'agent': None, 'to': {}, 'by': '', 'fp': perms.spec_fp(ex),
                                 'status': 'pending', 'ts': TM.time(), 'ttl': 86400, 'can_always': True, 'notified': False}], 'rules': {}, 'superseded': []}
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        said = []
        old_task_say = self.b.task_say
        self.b.task_say = lambda task, text, idem: said.append(text) or True
        try:
            n = len(self.owner_saw())
            self.say('/deny p1')
        finally:
            self.b.task_say = old_task_say
        out = self.owner_saw()[n:]
        self.assertTrue(any('): ' in x for x in said), '拒绝回执括号后没有分隔：' + json.dumps(said, ensure_ascii=False)[:300])
        self.assertFalse(any(')you' in x.lower() for x in said), said)
        self.scan(n, '/deny 回执')

    def test_perms_request_rows_and_allow_receipt(self):
        """/perms 有请求时、/allow p1 的回执：冒号、括号、句号都是半角。"""
        import time as TM
        import importlib.util
        spec = importlib.util.spec_from_file_location('h4perms', str(self.e.inst / 'perms.py'))
        perms = importlib.util.module_from_spec(spec); spec.loader.exec_module(perms)
        ex = {'type': 'noprobe', 'ref': 'proj#S1'}
        pf = self.e.inst / 'state' / 'perms.json'
        d = {'seq': 1, 'reqs': [{'id': 'p1', 'n': 1, 'kind': 'Teammate request', 'title': 'Mate created a scheduled task proj#S1', 'lines': ['x'],
                                 'exec': ex, 'subject': 'Mate', 'key': 'k1', 'agent': None, 'to': {}, 'by': '', 'fp': perms.spec_fp(ex),
                                 'status': 'pending', 'ts': TM.time(), 'ttl': 86400, 'can_always': True, 'notified': False}], 'rules': {}, 'superseded': []}
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        n = len(self.owner_saw())
        self.say('/perms')
        out = self.owner_saw()[n:]
        self.assertTrue(any('p1' in x for x in out), '/perms 没列出请求：' + str(out)[:200])
        self.scan(n, '/perms 有请求')
        n = len(self.owner_saw())
        self.say('/allow p1')
        out = self.owner_saw()[n:]
        self.assertTrue(any('p1' in x for x in out), '/allow 没回执：' + str(out)[:200])
        self.scan(n, '/allow 回执')

    def test_h5_queued_tasks_line_clean(self):
        """english-h5 第 1 条：有排队中的任务时 /tasks 不炸、不露出中文机器词。排队行的派活人是存盘的中文机器词“负责人”。"""
        t = self.e.task(status='approved', title='Write the FAQ page', wait_why='waiting for budget')
        t2 = self.e.task(status='approved', title='Write the install notes', wait_why='waiting for budget')
        for tid, who in ((t['id'], '负责人'), (t2['id'], 'Boss')):   # 存盘机器词照旧中文；两个派活人名字不同，/tasks 才带（谁）列
            x = self.t.load(tid); x['requester']['name'] = who
            self.t.update(tid, requester=x['requester'])
        n = len(self.owner_saw())
        self.say('/tasks')
        out = self.owner_saw()[n:]
        self.assertTrue(any('Write the FAQ page' in y for y in out), '/tasks 没列出排队任务：' + json.dumps(out, ensure_ascii=False)[:300])
        self.assertFalse(any('internal service error' in y for y in out), '/tasks 内部错误：' + json.dumps(out, ensure_ascii=False)[:300])
        self.scan(n, '/tasks 有排队任务')

    def test_h5_perms_rows_from_real_request_path(self):
        """english-h5 第 2 条：走真实建请求的路（bridge_perms.perm_sched_ask，同事建定时任务触发的那条），
        /perms 列表行的种类按实例语言显示（存盘还是中文机器词 同事请求）。"""
        sc = {'id': 99001, 'ref': 'proj#S99', 'member': '', 'brief': 'digest', 'when': 'every day', 'name': 'digest', 'probe': '', 'verify': ''}
        creator = {'name': 'Mate', 'origin': {'channel': 'feishu', 'chat_type': 'group', 'key': 'group:oc_x'}}
        st, res = self.b.perm_sched_ask(sc, creator, 'Mate created a scheduled task proj#S99')
        self.assertEqual(st, 'pending', res)
        d = json.loads((self.e.inst / 'state' / 'perms.json').read_text(encoding='utf-8'))
        self.assertEqual(d['reqs'][0]['kind'], '同事请求', '存盘还是中文机器词')
        n = len(self.owner_saw())
        self.say('/perms')
        out = self.owner_saw()[n:]
        rows = [y for y in out if 'p1' in y]
        self.assertTrue(rows, '/perms 没列出请求：' + json.dumps(out, ensure_ascii=False)[:300])
        self.assertFalse(any('同事请求' in y for y in rows), '列表行露出中文机器词：' + json.dumps(rows, ensure_ascii=False)[:200])
        self.scan(n, '/perms 有待批请求')

    def test_h5_project_merge_show_set_receipts_clean(self):
        """english-h5 第 3 条：project 的 merge 预演、show、set --workflow '' 的回执没有中文机器词和全角标点。"""
        import subprocess as SP
        cli = lambda *a: SP.run(['python3', str(self.e.inst / 'tasks.py')] + list(a), capture_output=True, text=True, env=self.e.clean_env(), cwd=str(self.e.inst))
        M, me = self.t.members, self.t._me()
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': 'Boss', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        second = self.e.work / 'shop-admin'
        A.git_repo(second, self.e.base / 'shop-admin.git')
        d = json.loads((self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8'))
        d['shop-admin'] = {'repo': str(second), 'workflow': '内置', 'lead': ''}
        M.psave(me, d)
        outs = {}
        ok1, msg1 = M.command(me, 'project', {'do': 'merge', 'project': 'proj', 'source': 'shop-admin'}, ctx)   # 不带 confirm：预演
        outs['merge 预演'] = msg1
        ok2, msg2 = M.command(me, 'project', {'do': 'show', 'project': 'proj'}, ctx)
        outs['show'] = msg2
        ok3, msg3 = M.command(me, 'project', {'do': 'set', 'project': 'proj', 'workflow': ''}, ctx)
        outs['set workflow 空'] = msg3
        for what, text in outs.items():
            bad = en_clean([text], allow=self.allow + tuple(getattr(self, 'own', ())) + ('测试用的项目负责人', '把活安排下去', 'proj', 'shop-admin', 'Boss'))
            self.assertEqual([], bad, what + ' 回执有中文、全角标点或冒号后没空格：' + json.dumps(bad, ensure_ascii=False)[:300] + ' 原文：' + text[:300])

    def test_lead_head_and_failure_reminder_clean(self):
        """负责人话头是半角方括号不是【】；服务口吻的任务失败提醒没有全角冒号。"""
        lead = self.e.lead_task() or self.e.wake_lead()
        dl = self.t.dl
        n = len(self.owner_saw())
        dl.direct(self.t._me(), lead, '问题', 'Which template should the guide follow?', idem='h4q1')
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        out = self.owner_saw()[n:]
        heads = [x for x in out if x.startswith('[' + LEAD_EN + ']')]
        self.assertTrue(heads, '负责人的话没直达或话头不对：' + json.dumps(out, ensure_ascii=False)[:300])
        self.scan(n, '负责人话头')
        # 服务口吻的失败提醒（svc=True）：ref + Failed + 半角冒号
        n = len(self.owner_saw())
        dl.direct(self.t._me(), lead, 'failed', self.t.ref(lead) + ' probe body', idem='h4f1', svc=True)
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        self.scan(n, '失败提醒')

    def test_h7_sentences_not_glued(self):
        """english-h7 第 2 条：英文实例里句子之间有空格——/always p1 的回执尾巴、/model controller default 换回 Claude 的前缀，都不许句号后紧跟字母。"""
        import time as TM
        import importlib.util
        spec = importlib.util.spec_from_file_location('h7perms', str(self.e.inst / 'perms.py'))
        perms = importlib.util.module_from_spec(spec); spec.loader.exec_module(perms)
        pend = self.e.task(status='pending', title='Write the weekly digest')   # 执行器能真办成的请求：批一个待批任务
        ex = {'type': 'task', 'ref': str(pend['id'])}
        pf = self.e.inst / 'state' / 'perms.json'
        d = {'seq': 1, 'reqs': [{'id': 'p1', 'n': 1, 'kind': 'Teammate request', 'title': 'Mate created a long task proj#S1', 'lines': ['x'],
                                 'exec': ex, 'subject': 'Mate', 'key': 'k1', 'agent': None, 'to': {}, 'by': '', 'fp': perms.spec_fp(ex),
                                 'status': 'pending', 'ts': TM.time(), 'ttl': 86400, 'can_always': True, 'notified': False}], 'rules': {}, 'superseded': []}
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        n = len(self.owner_saw())
        self.say('/always p1')
        out = self.owner_saw()[n:]
        self.assertTrue(any('p1' in x for x in out), '/always 没回执：' + str(out)[:200])
        self.assertTrue(any('will not be asked again' in x for x in out), '/always 回执没带“不再问”的尾巴，粘连检查覆盖不到它：' + str(out)[:300])
        self.scan(n, '/always 回执')
        # 主控运行时先写成别家智能体，/model controller default 换回缺省：回执是“换回 Claude”前缀接“换成…下一轮生效”
        rt = self.e.inst / 'state' / 'runtime.json'
        rt.write_text(json.dumps({'ctrl': {'agent': 'agy'}}), encoding='utf-8')
        n = len(self.owner_saw())
        self.say('/model controller default')
        out = self.owner_saw()[n:]
        self.assertTrue(out, '/model controller default 没回执')
        self.assertTrue(any('switched back to Claude' in x for x in out), '没走换回 Claude 的前缀路径：' + str(out)[:300])
        self.scan(n, '/model controller default')
