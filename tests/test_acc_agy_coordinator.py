"""别家智能体做主控的盲验收：只按 contract.md 写，不看实现。

约定和对应的测试组：
1. 默认实例里主控换成已登记的智能体都能开工；agy 拼出来的规则文件不超过 22KB（给主人的常驻提示词留 2KB），隐私和安全这类硬规矩在前 22KB 里（DefaultInstanceFit）。
2. /model 主控 X（成员也一样）当场核对这家能不能用（没装、没登录、规则装不下）：不能用就不换，回执说清为什么、怎么办，原来的照旧；
   回执说“换成了”就保证下一轮真能开工（SwitchTimeCheck）。
3. 主人加了常驻提示词导致超限：换的时候就拒并给出各节字节数；已在用的主控因主人后改提示词超限，那一轮回复说清，不悄悄换回 Claude（OverrunHandling）。
4. 对主人说话用“你”，不用主人的名字称呼主人，同类文案一并改（OwnerAddressedAsYou）。
5. 真实 agy 的截断只能用假 agy 模拟：按字节在 24KB 处截断规则文件，记下读到了什么（TruncatingFakeAgy）。

Input:  test_accept_flow.Inst 的临时实例（tests/bases.py）；假 agy、假 devin 装在夹具的 PATH 里，自动发现认它们装了；主人从 IM 入口发消息和斜杠命令
Output: unittest 结果
Pos:    tests/ 下的盲验收测试。断言只看主人收到的回执、下一轮开没开工、假程序读到了什么，不读内部存储；不联网，不跑真的 agy、devin、claude
"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
import test_acc_noclaude_chat as NC  # noqa: E402  只借它的假 devin；测试类不从这儿进
from test_acc_agent_discover import AGY_MODELS, DEVIN_MODELS  # noqa: E402

KB = 1024
AGY_CUT = 24 * KB            # 真 agy 按字节在这里截断规则文件（约定 5：这件事只能用假 agy 模拟）
FIT = 22 * KB                # 约定 1：默认实例拼出来的规则文件不超过这个数，剩下 2KB 留给主人自己的常驻提示词
AGY_MODEL, DEVIN_MODEL = 'gemini-4-neon-high', 'swe-2-1-max'
OWNER = '小王'               # 夹具里的主人名（test_accept_flow.Inst）
OWNER_SECTION = '老板自己加的长期要求'
LINE = '- 每周一上午汇总一次进度，写清做完了什么、卡在哪。'
END_MARK = '-（结尾记号）END-OF-OWNER-RULES'   # 主人那节的最后一行：agy 读全了才看得到
HARD = {'隐私': ('隐私和密钥', '私下的东西'), '安全': ('安全底线', '身份由钩子硬拦', '外部输入')}   # 硬规矩的记号：每类至少一个在前 22KB 里

CLAIMS = ('换成了', '换回了', '定下了', '下一轮生效')   # 回执里这些字样等于说“换好了”
WHY_RULES = r'(?s)(?=.*(规则|守则|提示词|系统提示))(?=.*(超过|超了|装不下|放不下|放不进|太长|上限|超限|字节))'   # 哪部分多大、超了什么，可以不在同一行
WHY_NOT_INSTALLED = r'没装|未安装|没有装|找不到|没找到|不存在|not installed'
WHY_NOT_LOGGED_IN = r'没登录|未登录|没登陆|not logged'
NOT_USABLE_WHY = r'没登录|未登录|没登陆|没装|未安装|not logged|not installed'   # 查“怎么办”前先去掉这些说原因的字样
NEXT_STEP = r'/agents\b|/model\b|装好|安装|装上|登录|再发|再试|重发|精简|删|缩短|改短|换回|改用'   # “怎么办”：给主人一个能做的下一步

# 假 agy：对话轮先把工作区里的规则文件按字节截到 24KB，记下文件多大、读到多少、读到了什么（存一份截下来的字节），再照官方的样子回话。
# 两种传输都记两种行：start（对话进程起到哪一步，起了才有）和 run（对话轮，发了提示才记）。`agy acp` 走 ACP：initialize 握手记 start，
# session/new、session/resume、session/load 开会话，之后每个 session/prompt 是一轮，method 记的是开会话用的那一个；
# 带 --input-format stream-json 的是官方无头模式，没有握手，进程一起就记 start。
# 带 --conversation 的是续接；agy.mode 写 nohook 时有一步工具没经过护栏钩子（真 agy 是钩子写钩子账，这里不写）。
FAKE_AGY = r'''
import json, os, sys, uuid
D = __DIR__
LIMIT = 24 * 1024
a = sys.argv[1:]
def rows(kind):
    p = os.path.join(D, 'calls.jsonl')
    out = [json.loads(l) for l in open(p).read().splitlines() if l.strip()] if os.path.exists(p) else []
    return [x for x in out if x.get('kind') == kind]
def rec(x): open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps(x, ensure_ascii=False) + '\n')
if a == ['models']:
    rec({'argv': a, 'kind': 'discovery', 'prog': 'agy'})
    print('Fetching available models...')
    sys.stdout.write(open(os.path.join(D, 'agy.models')).read()); sys.exit(0)
if a[:1] in (['--version'], ['--help']):
    rec({'argv': a, 'kind': 'discovery', 'prog': 'agy'})
    print('agy 1.0.0' if a[:1] == ['--version'] else '--input-format --output-format --conversation --model --effort --sandbox acp'); sys.exit(0)
def mode():
    p = os.path.join(D, 'agy.mode')
    return open(p).read().strip() if os.path.exists(p) else 'ok'
def record_rules(prompt, conv, method, argv):
    rp = os.path.join(os.getcwd(), '.agents', 'rules', 'yonty-bot.md')
    raw = open(rp, 'rb').read() if os.path.exists(rp) else bytes()
    cut = raw[:LIMIT]; rf = 'read-%d.rules' % (len(rows('run')) + 1)
    open(os.path.join(D, rf), 'wb').write(cut)
    rec({'argv': argv, 'kind': 'run', 'prog': 'agy', 'conversation': conv, 'method': method, 'cwd': os.getcwd(), 'rules_path': rp,
         'file_bytes': len(raw), 'read_bytes': len(cut), 'truncated': len(raw) > LIMIT, 'read_file': rf, 'prompt': prompt})
    return len(raw) > LIMIT
def acp():
    st = {'model': 'other-model', 'thought_level': 'low'}
    choices = {'model': ['gemini-4-neon', 'other-model'], 'thought_level': ['low', 'medium', 'high', 'xhigh']}
    sid, resumed, opened = [''], [False], ['']   # opened：这一段会话是用哪个方法开的，之后的提示都记它
    w = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
    note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid[0], 'update': u}})
    ans = lambda i, r: w({'jsonrpc': '2.0', 'id': i, 'result': r})
    opts = lambda: [{'id': k, 'currentValue': st[k], 'options': [{'value': v} for v in choices[k]]} for k in ('model', 'thought_level')]
    for line in sys.stdin:
        try: m = json.loads(line)
        except ValueError: continue
        meth, p, i = m.get('method'), m.get('params') or {}, m.get('id')
        if meth == 'initialize': rec({'argv': a, 'kind': 'start', 'prog': 'agy', 'method': meth}); ans(i, {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True, 'resume': True}})
        elif meth in ('session/new', 'session/load', 'session/resume'):
            sid[0] = p.get('sessionId') or 'conv-' + uuid.uuid4().hex[:8]; resumed[0] = meth != 'session/new'; opened[0] = meth
            try: os.chdir(p.get('cwd') or os.getcwd())
            except OSError: pass
            ans(i, dict({'sessionId': sid[0]} if meth == 'session/new' else {}, configOptions=opts()))
        elif meth == 'session/set_config_option':
            if p.get('configId') in st and p.get('value') in choices.get(p.get('configId'), []): st[p['configId']] = p['value']
            ans(i, {'configOptions': opts()})
        elif meth == 'session/prompt':
            prompt = ''.join(b.get('text') or '' for b in p.get('prompt') or [])
            trunc = record_rules(prompt, sid[0], opened[0], a)
            if mode() == 'nohook':
                note({'sessionUpdate': 'tool_call', 'toolCallId': '2', 'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'ls'}, 'rawInput': {'CommandLine': 'ls'}})
                note({'sessionUpdate': 'tool_call_update', 'toolCallId': '2', 'status': 'completed'})
            text = 'AGY-REPLY' + ('-RESUMED' if resumed[0] else '-NEW') + ('-TRUNCATED-RULES' if trunc else '')
            note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': text}})
            note({'sessionUpdate': 'usage_update', 'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1})
            ans(i, {'stopReason': 'end_turn'})
        elif meth == 'session/cancel': sys.exit(0)
    sys.exit(0)
if a == ['acp']: acp()
if '--input-format' not in a: sys.exit(0)   # 别的子命令不是对话轮
rec({'argv': a, 'kind': 'start', 'prog': 'agy', 'method': 'stream-json'})
conv = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv-' + uuid.uuid4().hex[:8]
model = a[a.index('--model') + 1] if '--model' in a else 'unknown'
line = sys.stdin.readline()
try: prompt = json.loads(line)['message']['content']
except Exception: prompt = line
trunc = record_rules(prompt, conv, 'stream-json', a)
e = lambda **k: print(json.dumps(k, ensure_ascii=False), flush=True)
e(event='init', init={'model': model}, conversation_id=conv)
if mode() == 'nohook':
    step = lambda st: e(event='step_update', step_update={'step_index': 2, 'state': st, 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'parameters': {'CommandLine': 'ls'}}})
    step('ACTIVE'); step('DONE')
text = 'AGY-REPLY' + ('-RESUMED' if '--conversation' in a else '-NEW') + ('-TRUNCATED-RULES' if trunc else '')
e(event='step_update', step_update={'step_index': 3, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': text, 'usage': {}})
e(event='result', result={'conversation_id': conv, 'status': 'SUCCESS', 'response': text})
'''



def pad(n):
    """主人写的长期要求正文：不短于 n 字节，最后一行是结尾记号（agy 读全了才看得到）。"""
    out = []
    while sum(len(x.encode()) + 1 for x in out) < n: out.append(LINE)
    return '\n'.join(out + [END_MARK])


def claims_switched(text): return any(w in text for w in CLAIMS)


SECTION_SIZE = r'[“"「]([^”"」\n]*)[”"」][：:]?\s*(\d[\d,]*)\s*字节'   # 各节字节数的一项：“节名”1234 字节（第 1 组节名，第 2 组字节数）


def names_owner(text):
    """回执是不是用主人的名字称呼主人。各节字节数里引号包着的节名是守则原文（“什么事自己办，什么事要某人点头”1234 字节），是引用，不算。"""
    return OWNER in re.sub(SECTION_SIZE, '', text)


def section_sizes(text):
    """回执里“某一节 N 字节”的写法：“节名”1234 字节（rules_size 现在的写法）优先；没有引号的“节名：1234 字节”“节名 1234 字节”、
    表格行“| 节名 | 1234 |”也认。返回 {节名: 字节}。"""
    def grab(pat): return {m.group(1).strip().lstrip('；;，,、。'): int(m.group(2).replace(',', '')) for m in re.finditer(pat, text)}
    plain = r'([^\s“”"「」|：:\n]{2,40})[：:\s]\s*(\d[\d,]*)\s*字节'
    table = r'\|\s*([^|\n]{2,40}?)\s*\|\s*(\d[\d,]*)\s*\|'
    return grab(SECTION_SIZE) or grab(plain) or grab(table)


def has_next_step(text): return bool(re.search(NEXT_STEP, re.sub(NOT_USABLE_WHY, '', text)))


class Base(TB.ProductThreadsCase):
    def setUp(self):
        super().setUp()
        self.e = A.Inst(self)
        self.b, self.t = self.e.b, self.e.t
        self.b.stream_claude = self.e.real_stream   # 主人的聊天走真的调用链；只看假程序收到的调用
        self.b.CHAT_KEEPALIVE_MIN = 0   # 6.5.0 主幕僚变更验收口径：agy ACP 接入常驻复用后，本夹具按每轮冷起验 session/resume 与 agy.mode，照 test_acc_ctrl_stream_card 关掉常驻
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-agyc-'))
        self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        (self.fdir / 'agy.models').write_text(AGY_MODELS, encoding='utf-8')
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS, encoding='utf-8')

    def install(self, name, logged_in=True):
        """把假程序装进夹具的 bin（PATH 最前）：自动发现认它装了。devin 的登录状态由 logged_in 给。"""
        src = {'agy': FAKE_AGY, 'devin': NC.DEVIN}[name]
        p = self.e.bin / name
        p.write_text(f'#!{sys.executable}\n' + src.replace('__DIR__', repr(str(self.fdir))), encoding='utf-8')
        p.chmod(0o755)
        if name == 'devin': (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n' if logged_in else 'Not logged in\n', encoding='utf-8')

    def ready(self, agent):
        """主人照日常办法给这家定默认模型（/agents default）；/model 里它排在可用的一栏。"""
        model = {'agy': AGY_MODEL, 'devin': DEVIN_MODEL}[agent]
        self.assertIn(model, self.cmd(f'/agents default {agent} {model}'))
        usable = next((x for x in self.cmd('/model').splitlines() if x.startswith('可用：')), '')
        self.assertIn(f'（{agent}', usable, f'夹具前提：{agent} 应当在可用的一栏')

    def agy_mode(self, mode): (self.fdir / 'agy.mode').write_text(mode, encoding='utf-8')

    def rows(self, agent, kind):
        f = self.fdir / 'calls.jsonl'
        rows = [json.loads(l) for l in f.read_text(encoding='utf-8').splitlines()] if f.exists() else []
        return [r for r in rows if r.get('prog') == agent and r.get('kind') == kind]

    def runs(self, agent): return self.rows(agent, 'run')
    def starts(self, agent): return self.rows(agent, 'start')   # 对话进程起到哪一步：起了才有行。只看 run 分不出“没发提示”和“没起”

    def read_rules(self, run):
        """假 agy 这一轮读到的规则文件（按字节截到 24KB 之后的原样字节）。"""
        return (self.fdir / run['read_file']).read_bytes()

    def claude_calls(self):
        """假 Claude 收到的调用（每次一个文件）。"""
        return sorted(p.name for p in self.e.fake_state.glob('call*.json')) if self.e.fake_state.exists() else []

    def started(self, name):
        """假程序到目前接过的轮数：Claude 看调用文件，agy 看对话轮，devin 看开会话（它一轮记两行）。"""
        if name == 'claude': return len(self.claude_calls())
        if name == 'devin': return len([r for r in self.runs('devin') if r.get('method') in ('session/new', 'session/load')])
        return len(self.runs(name))

    def fire(self, text, **kw):
        ev = self.e.ev(text, **kw)
        n = len(self.e.sent)
        self.b.dispatch(ev)
        self.e.drain()
        return ev, '\n'.join(c for a, mid, c in self.e.sent[n:] if a == 'reply' and mid == ev['message_id'])

    def cmd(self, text, **kw):
        ev, out = self.fire(text, **kw)
        self.assertTrue(out.strip(), f'{text}：服务应当当场回话。全部输出：{self.e.out()[-1000:]}')
        return out

    def say(self, text, **kw): return self.fire(text, **kw)[1]

    def owner_adds(self, n, title=OWNER_SECTION):
        """主人给主控加了长期的规矩：接在实例守则最后（主控每一轮都带的规则文件里，主人自己加的那部分）。返回加进去的那一节。"""
        section = f'\n## {title}\n\n' + pad(n) + '\n'
        p = self.e.inst / 'rules.md'
        p.write_text(p.read_text(encoding='utf-8').rstrip('\n') + '\n' + section, encoding='utf-8')
        return section

    def project_prompt(self, n):
        """主人给项目写了常驻提示词（tasks.py persona 写的就是这个文件）：这个项目的成员和任务每一轮都带。"""
        d = self.e.inst / 'prompts' / '项目'; d.mkdir(parents=True, exist_ok=True)
        (d / 'proj.md').write_text('# 项目的长期要求\n' + pad(n) + '\n', encoding='utf-8')

    def refuses(self, receipt, why, what):
        """约定 2 的一条“不能用”回执：没说换好了，说清为什么、怎么办。"""
        self.assertFalse(claims_switched(receipt), f'{what}：不能用却说换好了。{receipt!r}')
        self.assertTrue(re.search(why, receipt), f'{what}：回执没说清为什么。{receipt!r}')
        self.assertTrue(has_next_step(receipt), f'{what}：回执没说怎么办。{receipt!r}')

    def controller(self):
        """/model 第一行：现在的主控是谁。"""
        return self.cmd('/model').splitlines()[0]

    def still_on_claude(self, what):
        """原来的主控（Claude）照旧：主人下一句话还是它接的，/model 第一行也还是它。"""
        n, out = len(self.claude_calls()), self.say('换了以后再说一句')
        self.assertEqual(len(self.claude_calls()), n + 1, f'{what}：下一句话应当还是原来的主控接。主人收到：{out!r}')
        self.assertIn('做完了', out)
        first = self.controller()
        self.assertRegex(first, r'Claude', f'{what}：/model 里主控应当还是 Claude。{first!r}')
        self.assertNotRegex(first, r'(?i)agy|antigravity', f'{what}：不能用却说换好了，/model 里主控成了 agy。{first!r}')


class DefaultInstanceFit(Base):
    def test_switch_to_registered_agent_starts_next_turn(self):
        """约定 1：默认实例里，主控换成已登记的智能体（agy、devin，再换回内置的 claude），回执说换好了，下一轮就真由它开工。
        pi、zcode 这里没有假程序，没测。"""
        self.install('agy'); self.install('devin'); self.ready('agy'); self.ready('devin')
        for name, reply in (('agy', 'AGY-REPLY'), ('devin', 'DEVIN-REPLY'), ('claude', '做完了')):
            with self.subTest(agent=name):
                n = self.started(name)
                receipt = self.cmd(f'/model 主控 {name}')
                self.assertTrue(claims_switched(receipt), receipt)
                out = self.say(f'换到 {name} 以后的第一句')
                self.assertIn(reply, out, f'换成 {name} 以后下一轮没开工。主人收到：{out!r}')
                self.assertEqual(self.started(name), n + 1, f'下一轮应当由 {name} 接')

    def test_agy_turn_goes_over_acp(self):
        """约定 1（钉住传输）：默认实例里主控换成 agy，下一轮走 ACP——`agy acp` 起进程、握上手（initialize）以后新开会话（session/new），提示从这个会话发。
        缺省退回 stream-json 也照样开工、照样读规则，这个文件里别的测试分不出来，这里认死。"""
        self.install('agy'); self.ready('agy')
        receipt, out = self.cmd('/model 主控 agy'), self.say('你好')
        self.assertIn('AGY-REPLY', out, f'默认实例里主控换成 agy 以后没开工。回执：{receipt!r}；主人收到：{out!r}')
        self.assertEqual([r['method'] for r in self.starts('agy')], ['initialize'], 'agy 这一轮没经 ACP 握手就开工了')
        run = self.runs('agy')[-1]
        self.assertEqual(run['argv'], ['acp'], f'agy 这一轮不是 `agy acp` 起的：{run["argv"]!r}')
        self.assertEqual(run['method'], 'session/new', f'agy 这一轮不是新开的 ACP 会话（退回了 stream-json？）：{run["method"]!r}')

    def test_default_rules_file_fits_in_22k_with_hard_rules_first(self):
        """约定 1：默认实例（没改守则）里 agy 读到的规则文件不超过 22KB、没被截断；隐私和安全这类硬规矩都在前 22KB 里。"""
        self.install('agy'); self.ready('agy')
        receipt, out = self.cmd('/model 主控 agy'), self.say('你好')
        self.assertTrue(self.runs('agy'), f'默认实例里主控换成 agy 以后没开工。回执：{receipt!r}；主人收到：{out!r}')
        run = self.runs('agy')[-1]
        self.assertFalse(run['truncated'], '默认实例的规则文件就被 agy 截断了')
        self.assertLessEqual(run['file_bytes'], FIT, f"默认实例的规则文件 {run['file_bytes']} 字节，超过 22KB，没给主人的常驻提示词留 2KB")
        raw = self.read_rules(run)
        self.assertEqual((len(raw), run['read_bytes']), (run['file_bytes'], run['file_bytes']))
        for kind, marks in HARD.items():
            hit = [x for x in (raw.find(m.encode()) for m in marks) if x >= 0]
            self.assertTrue(hit, f'agy 读到的规则里找不到{kind}类硬规矩（{"、".join(marks)}）')
            self.assertLess(min(hit), FIT, f'{kind}类硬规矩不在前 22KB 里')

    def test_default_leaves_2k_for_owner_prompts(self):
        """约定 1：默认的规则文件给主人自己的常驻提示词留了 2KB：主人加不到 2KB 的长期要求，agy 照样开工，读全（结尾记号也在）。"""
        self.install('agy'); self.ready('agy')
        added = self.owner_adds(2 * KB - 256)
        self.assertLessEqual(len(added.encode()), 2 * KB, '夹具：主人这次加的应当在 2KB 以内')
        receipt, out = self.cmd('/model 主控 agy'), self.say('你好')
        self.assertIn('AGY-REPLY', out, f'主人只加了 {len(added.encode())} 字节的长期要求，agy 就开不了工。回执：{receipt!r}；主人收到：{out!r}')
        run = self.runs('agy')[-1]
        self.assertFalse(run['truncated'], f"主人加了 {len(added.encode())} 字节，agy 读到的规则文件就被截断了")
        self.assertIn(END_MARK.encode(), self.read_rules(run), 'agy 没读到主人那节的结尾')


class SwitchTimeCheck(Base):
    def test_rules_do_not_fit_refused_at_switch(self):
        """约定 2：规则装不下时 /model 主控 agy 当场拒：不说换成了，说清为什么、怎么办，原来的主控照旧，agy 一次都不起。"""
        self.install('agy'); self.ready('agy'); self.owner_adds(30 * KB)
        self.refuses(self.cmd('/model 主控 agy'), WHY_RULES, '规则装不下')
        self.still_on_claude('规则装不下')
        self.assertEqual((self.starts('agy'), self.runs('agy')), ([], []), '规则装不下就不该起 agy')

    def test_said_switched_means_next_turn_really_starts(self):
        """约定 2：回执说“换成了”，下一轮就真能开工。默认实例和主人加了装不下的长期要求的实例各试一次：
        要么当场拒（不说换好了），要么下一轮 agy 真开了工、读到的规则文件没被截断。"""
        self.install('agy'); self.ready('agy')
        receipt = self.cmd('/model 主控 agy')
        self.assertTrue(claims_switched(receipt), receipt)
        self.assertIn('AGY-REPLY', self.say('默认实例的第一句'))
        self.assertFalse(self.runs('agy')[-1]['truncated'])
        self.owner_adds(30 * KB)
        self.cmd('/model 主控 claude')
        n = len(self.runs('agy'))
        receipt = self.cmd('/model 主控 agy')
        if claims_switched(receipt):
            out = self.say('主人加了长期要求以后的第一句')
            self.assertIn('AGY-REPLY', out, f'回执说换好了（{receipt!r}），下一轮却没开工。主人收到：{out!r}')
            self.assertEqual(len(self.runs('agy')), n + 1)
            self.assertFalse(self.runs('agy')[-1]['truncated'], 'agy 带着被截断的规则文件开了工')
        else:
            self.refuses(receipt, WHY_RULES, '规则装不下')

    def test_not_installed_refused_at_switch(self):
        """约定 2：没装时 /model 主控 agy 当场拒：不说换成了，说清为什么、怎么办，原来的主控照旧。"""
        self.refuses(self.cmd('/model 主控 agy'), WHY_NOT_INSTALLED, '没装')   # 这台机器上没装 agy
        self.still_on_claude('没装')
        self.assertEqual((self.starts('agy'), self.runs('agy')), ([], []), '没装就不该起 agy')

    def test_not_logged_in_refused_at_switch(self):
        """约定 2：装了没登录时 /model 主控 devin 当场拒：不说换成了，说清为什么、怎么办，原来的主控照旧。"""
        self.install('devin', logged_in=False)
        self.refuses(self.cmd('/model 主控 devin'), WHY_NOT_LOGGED_IN, '没登录')
        self.still_on_claude('没登录')
        self.assertEqual(self.runs('devin'), [])

    def test_member_switch_checks_the_same_way(self):
        """约定 2（成员也一样）：给成员换 agy，没装、成员的规则装不下（项目的常驻提示词太长）都当场拒，不说定下了；
        成员被叫起来的下一轮照旧用原来的智能体。"""
        with self.subTest(cause='没装'):
            self.refuses(self.cmd(f'/model 负责人 agy {AGY_MODEL}'), WHY_NOT_INSTALLED, '成员换 agy（没装）')
        self.install('agy'); self.ready('agy'); self.project_prompt(30 * KB)
        with self.subTest(cause='规则装不下'):
            self.refuses(self.cmd(f'/model 负责人 agy {AGY_MODEL}'), WHY_RULES, '成员换 agy（规则装不下）')
        self.e.wake_lead()   # 负责人被叫起来一轮
        with self.subTest(cause='成员的下一轮'):
            line = '\n'.join(x for x in self.cmd('/model').splitlines() if '负责人' in x)
            self.assertIn('成员 负责人', line, '/model 里应当列着负责人这一轮')
            self.assertIn('Claude', line, f'成员没用原来的智能体：{line!r}')
            self.assertNotIn('Antigravity', line, f'不能用却说定下了，成员这一轮就用上了 agy：{line!r}')


class OverrunHandling(Base):
    def test_switch_time_refusal_lists_section_sizes(self):
        """约定 3：主人加了长期要求导致超限，换的时候就拒，回执给出各节字节数（最大的一节就是主人加的那节）。"""
        self.install('agy'); self.ready('agy')
        added = self.owner_adds(30 * KB)
        receipt = self.cmd('/model 主控 agy')
        self.refuses(receipt, WHY_RULES, '规则装不下')
        sizes = section_sizes(receipt)
        self.assertGreaterEqual(len(sizes), 2, f'回执没给出各节字节数：{receipt!r}')
        mine = sizes.get(OWNER_SECTION)
        self.assertIsNotNone(mine, f'各节字节数里没有主人加的那一节“{OWNER_SECTION}”：{receipt!r}')
        self.assertTrue(len(added.encode()) * 0.9 <= mine <= len(added.encode()) * 1.1, f'“{OWNER_SECTION}”的字节数不对：回执 {mine}，实际约 {len(added.encode())}')

    def test_running_coordinator_overrun_is_explained_and_not_fallen_back(self):
        """约定 3：主控已在用 agy，主人后来加了长期要求超限：那一轮回复说清（没开工、为什么、怎么办）；
        不悄悄换回 Claude（没起 Claude，主控还是 agy，主人删掉那段后下一轮照常由 agy 开工）。"""
        self.install('agy'); self.ready('agy')
        self.cmd('/model 主控 agy')
        self.assertIn('AGY-REPLY', self.say('第一句'))
        p = self.e.inst / 'rules.md'; before = p.read_text(encoding='utf-8')
        self.owner_adds(30 * KB)
        n_start, n_run, n_cl = len(self.starts('agy')), len(self.runs('agy')), len(self.claude_calls())
        out = self.say('主人加完长期要求以后的一句')
        self.assertNotIn('AGY-REPLY', out, 'agy 带着被截断的规则文件开了工')
        self.assertEqual((len(self.starts('agy')), len(self.runs('agy')), len(self.claude_calls())), (n_start, n_run, n_cl), '这一轮不该起 agy（进程没多起、提示没多发），也不该悄悄换成 Claude 接')
        self.assertTrue(re.search(WHY_RULES, out), f'这一轮没说清为什么没开工。主人收到：{out!r}')
        self.assertTrue(has_next_step(out), f'这一轮没说清怎么办。主人收到：{out!r}')
        self.assertRegex(self.controller(), r'(?i)agy|antigravity', '主控被悄悄换走了')
        p.write_text(before, encoding='utf-8')
        self.assertIn('AGY-REPLY', self.say('删掉那段以后的一句'), '主控没留在 agy 上')
        self.assertEqual(len(self.claude_calls()), n_cl)


class OwnerAddressedAsYou(Base):
    def test_switch_back_hint_does_not_name_the_owner(self):
        """约定 4：告诉主人怎么换回 Claude 的话里不称呼主人的名字（例：“要换回 Claude，发 /model 主控 claude”）。
        agy 有一步没过护栏钩子停下时会说这句话；主人后改提示词超限的那一轮和之后的 /status 也是对主人说话，一并看。"""
        self.install('agy'); self.ready('agy')
        self.cmd('/model 主控 agy')
        self.agy_mode('nohook')
        stopped = self.say('你好')
        self.assertTrue(('/model 主控 claude' in stopped or '换回' in stopped), f'护栏钩子没管到的那一轮：这句回执应当告诉主人怎么换回 Claude。{stopped!r}')
        self.agy_mode('ok'); self.owner_adds(30 * KB)
        overrun = self.say('主人加完长期要求以后的一句')
        self.assertNotIn('AGY-REPLY', overrun, '夹具：主人加长了规则以后这一轮应当开不了工')
        for what, out in (('护栏钩子没管到的那一轮', stopped), ('主人后改提示词超限的那一轮', overrun), ('之后的 /status', self.cmd('/status'))):
            with self.subTest(when=what):
                self.assertFalse(names_owner(out), f'{what}：对主人说话不该称呼主人的名字。{out!r}')

    def test_task_detail_for_owner_does_not_name_the_owner(self):
        """约定 4 的同类：主人私聊里看一个等批任务的详情，回执是让主人去批准，却不该用主人的名字称呼主人；待办列表已经是“等你批”。"""
        t = self.e.task(owner=False, status='pending', title='等批的活')
        out = self.cmd(f"/task proj#{t['num']}")
        self.assertIn('/approve', out, '夹具：这句回执应当是让主人去批的')
        self.assertFalse(names_owner(out), f'对主人说话不该称呼主人的名字。{out!r}')
        self.assertFalse(names_owner(self.cmd('/todo')))


class TruncatingFakeAgy(Base):
    def run_fake(self, size):
        """直接起假 agy 跑一轮：工作区的规则文件正好 size 字节（多字节汉字，按字节截会截在字中间）。返回 (文件原样, 这一轮的记录)。"""
        self.install('agy')
        ws = self.fdir / f'ws-{size}'; (ws / '.agents' / 'rules').mkdir(parents=True)
        raw = ('规' * (size // 3)).encode() + b'x' * (size % 3)
        (ws / '.agents' / 'rules' / 'yonty-bot.md').write_bytes(raw)
        n = len(self.runs('agy'))
        r = subprocess.run([sys.executable, str(self.e.bin / 'agy'), '--input-format', 'stream-json', '--output-format', 'stream-json', '--model', 'm'],
                           input=json.dumps({'event': 'user', 'message': {'content': '你好'}}) + '\n', capture_output=True, text=True, cwd=str(ws), env=self.e.clean_env(), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.runs('agy')), n + 1)
        return raw, self.runs('agy')[-1]

    def test_fake_agy_truncates_by_bytes_and_records_what_it_read(self):
        """约定 5：真实 agy 的截断只能这样模拟：假 agy 把规则文件按字节截到 24KB，记下文件多大、读到多少、读到了什么（截下来的字节原样留着）；不超的时候读全。"""
        for size, cut in ((9 * KB, 9 * KB), (30 * KB, AGY_CUT)):
            with self.subTest(size=size):
                raw, run = self.run_fake(size)
                self.assertEqual((run['file_bytes'], run['read_bytes'], run['truncated']), (size, cut, size > AGY_CUT), run)
                self.assertEqual(self.read_rules(run), raw[:cut])

    def test_service_never_hands_agy_a_file_that_gets_cut(self):
        """约定 5 的用处：假 agy 模拟的截断一次都不该真的发生——主控已在用 agy、主人后来把规则加长了，
        接下来说什么 agy 都不会带着被截的规则开工（宁可这一轮不开工）。"""
        self.install('agy'); self.ready('agy')
        self.cmd('/model 主控 agy')
        self.assertIn('AGY-REPLY', self.say('加长以前先说一句'))
        self.owner_adds(30 * KB)
        self.say('加长以后的第一句'); self.say('加长以后的第二句')
        cut = [(r['file_bytes'], r['read_bytes']) for r in self.runs('agy') if r['truncated']]
        self.assertEqual(cut, [], f'服务把会被截断的规则文件交给了 agy（文件字节数, agy 读到的字节数）：{cut}')
        self.assertNotIn('-TRUNCATED-RULES', self.e.out())


if __name__ == '__main__':
    unittest.main()
