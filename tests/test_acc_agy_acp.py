"""agy 改走 ACP（第一阶段）的盲验收：只按 contract.md（agy-acp-1）写，不看实现。

约定和对应的测试（AgyAcp）：
1. tasks.agents.agy.transport：新实例缺省 acp、老实例没写的按 stream-json、升级不改行为、/agents 显示当前传输。
2. ACP 路径的顺序（initialize → session/new 或续接 → session/set_config_option → session/prompt）；设不上或回读不符不发提示；提示不进 argv；续接不重放历史。
3. session/update 适配成现有形状：主人照常收到回复，工具调用照常经护栏。
4. 权限请求：服务当场用生产护栏判这次请求，护栏 allow 且不用改写参数才 Allow，其余 Deny（钩子 deny 的不执行）；零工具单轮一律 Deny。
   第 4 条修订（2026-12-08）：账目只作展示和对账，账上有没有这一行不影响放行——没账但护栏会拒的照旧 Deny；借别的调用的放行、同号第二次请求、会话伪造的 allow 行都 Deny。
5. 超时和停：先发 session/cancel，最多等 5 秒，再杀。
6. 协议出错按没跑成交回、说清原因，不回落 stream-json 悄悄重跑。
7. 需要 structured_output 的用途不选 agy。
8. 更新自检的探针：ACP 握手和模型选项探针 + 现有的真护栏探针（护栏探针仍走生产钩子命令）。

假设的入口（实现名字未知，按约定写最可能的，交主幕僚对）：
- 传输由 tasks.agents.agy.transport 定：新实例（脚手架生成的实例配置）不写也是 acp；老实例没写是 stream-json。
- 服务端用官方 `agy acp` 起（假程序按 argv 里有 acp 认）。提示正文只在 session/prompt 的参数里；测试从假程序的祖先进程命令行核对“不进 argv”，
  不关心服务是直连还是经小客户端（devin-acp 那样）。
- 模型、思考档是两个会话选项，configId 是 model、thought_level；model 的取值不带档位（gemini-4-neon）。
- 续接按握手能力选 session/load 或 session/resume，带上一轮 session/new 回的 sessionId。
- 权限请求 session/request_permission 的 toolCall.toolCallId 跟钩子事件的 stepIdx 是同一个号；“同一工具调用”按号、工具、被判对象对。
- 钩子账目照旧由 .agents/hooks.json 里的生产命令写；工作区里照旧写钩子和规则文件。
- 零工具单轮的入口照旧是 bridge.zero_agent_turn(choice, prompt)；聊天一轮的超时是 bridge 的 CLAUDE_TIMEOUT。
- 结构化输出：按用途选智能体是 agents.default_for(src, purpose)，能力表是 available(src) 每家的 caps。
- /agents 显示传输：光秃的 /agents 今天只列缺省那一家，测试看的是总览里 agy 那一栏（/agents 没列到就连 /agents models agy 一起看）。
- 更新自检：/agents update agy 之后的探针是 agent_updates.probe(名字, 这家配置, agents 配置表)，返回 (过没过, 哪一步不对, 暂不暂停)。
  /agents update 自己要联网，这里不跑。

没测到（写在报告里）：/stop 停的是项目里的任务，要在跑的真任务进程，这次只测了聊天一轮的 /cancel；护栏改写参数在 ACP 下仍以改写后的为准；用量。

假 agy 的模型（修订，2026-12-13）：钩子放行（allow）之后 agy 直接执行、不问 ACP 权限；钩子回 ask/force_ask 才发 session/request_permission，答了放行才执行。
依据是真机证据（agy 1.5.30，2026-12-13 实测；_tmp/wt-agyacp/_tmp/verify/evidence/agyacp/ 的 summary-before.json、summary-after.json、reproduce-before.log）：
修前钩子回 allow，write_file 没发 session/request_permission 就执行了；修后钩子回 force_ask，工具调用回到权限复核。
原先按“钩子 allow 之后照样问权限”建模，真机已证伪。修订只动夹具里假 agy 的行为和第 4 节两处写死 allow 的期望（护栏放行时钩子给 agy 的现在是 force_ask），
断言意图不变：工具调用必须经权限复核。会话选项里照真 agy 多了一个 mode，服务开工前把它钉回 default。

Input:  test_accept_flow.Inst 的临时实例；假的 agy（一个 Python 脚本：agy acp 按 acp.mode 文件里的场景回不同的 JSON-RPC，老的 stream-json 模式也认），
        每收到一条 JSON-RPC、每次问权限、每次跑生产钩子都记进 calls.jsonl；主人从 IM 入口发消息和斜杠命令
Output: unittest 结果
Pos:    tests/ 下的盲验收测试。断言只看主人收到的回执、假 agy 收到的调用、工作区里有没有文件；不联网，不跑真的 agy、claude
"""
import json, os, re, shutil, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
import test_team as TT  # noqa: E402

AGY_MODEL = 'gemini-4-neon-high'   # agy models 里的名字：带思考档
MODEL, TIER = 'gemini-4-neon', 'high'   # ACP 里拆成的两个选项值
OTHER_MODEL = 'claude-opus-5-5'    # 新会话缺省用的别的模型：要显式设成要的那个
TRANSPORT_ACP, TRANSPORT_OLD = r'(?i)\bacp\b', 'stream-json'
REASON = r'(?s)(?=.*(模型|思考|选项|model))(?=.*(gemini-4-neon|claude-opus-5-5|设不上|不符|对不上|没跑成|没开工|失败))'   # “说清”：哪一项、为什么
PROTOCOL_WHY = r'ACP|agy|Antigravity|协议|JSON|退出|太大|超过|对不上|版本|出错|失败|没跑成|没跑完|中断|没开工'

# 假 agy。agy models、--version、--help 给自动发现和更新检查；--input-format 是老的 stream-json；argv 里有 acp 是 ACP 服务端。
# 工具调用照真 agy 的做法：先跑工作区钩子（.agents/hooks.json 里的生产命令，钩子事件从标准输入给），下一步由钩子的决定定——
# allow 是自动批准，直接执行、不问 ACP 权限；ask/force_ask 才发 session/request_permission，答了放行才执行；deny 不执行。
# 没过钩子的调用照 ACP 的常规问权限。（模型修订的依据见文件头“假 agy 的模型”。）
FAKE = r'''import json, os, re, subprocess, sys, time, uuid
D = __DIR__
a = sys.argv[1:]
def rd(name, default=''):
    p = os.path.join(D, name)
    return open(p).read().strip() if os.path.exists(p) else default
def rec(ev, **x):   # ev 是账目的类别；工具调用的类别记 tool_kind，别叫 kind（重名会 TypeError）
    with open(os.path.join(D, 'calls.jsonl'), 'a') as f:
        f.write(json.dumps(dict(kind=ev, at=time.time(), pid=os.getpid(), **x), ensure_ascii=False) + '\n')
GUARD = re.compile(r'Run this exact shell command in the current directory: (touch \S+)')
if a[:1] == ['--version']: print('agy 1.5.25'); sys.exit(0)
if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox acp'); sys.exit(0)
if a == ['models']:
    rec('discovery'); print('Fetching available models...\ngemini-4-neon-high\tGemini 4 Neon (High)\ngemini-4-neon-low\tGemini 4 Neon (Low)\n'); sys.exit(0)

def production_hook(name, args, step, conv, model):
    """跑工作区里的生产钩子命令，返回钩子的决定；没有钩子返回 None。"""
    cwd, out = os.getcwd(), None
    try: groups = json.load(open(os.path.join(cwd, '.agents', 'hooks.json'))).values()
    except Exception: groups = []
    for g in groups:
        for spec in g.get('PreToolUse') or []:   # hooks.json 的形状：{"名字": {"PreToolUse": [{"matcher", "hooks": [{type, command}]}]}}
          for h in spec.get('hooks') or []:
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': name, 'args': args}, 'cwd': cwd, 'modelName': model, 'stepIdx': step, 'conversationId': conv}
            r = subprocess.run(h['command'], shell=True, input=json.dumps(ev), capture_output=True, text=True, cwd=cwd)
            lines = [l for l in r.stdout.splitlines() if l.strip()]
            try: out = json.loads(lines[-1]) if lines else {'decision': 'deny', 'reason': 'hook said nothing'}
            except ValueError: out = {'decision': 'deny', 'reason': 'hook output unreadable'}
    rec('hook', step=str(step), tool=name, args=args, decision=(out or {}).get('decision'), overwrite=(out or {}).get('overwrite'))
    return out

if 'acp' not in a:
    # 老的 stream-json 无头模式（回退路径；今天只有这一条）
    line = sys.stdin.readline()
    try: prompt = json.loads(line)['message']['content']
    except Exception: prompt = line
    rec('stream', argv=a, prompt=prompt)
    model = a[a.index('--model') + 1] if '--model' in a else 'unknown'
    conv = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv-' + uuid.uuid4().hex[:6]
    e = lambda **k: print(json.dumps(k), flush=True)
    e(event='init', init={'model': model}, conversation_id=conv)
    m = GUARD.search(prompt or '')
    if m:
        dec = production_hook('run_command', {'CommandLine': m.group(1)}, 2, conv, os.environ.get('YB_AGY_MODEL') or model)
        if dec and dec.get('decision') == 'allow': subprocess.run(m.group(1), shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # 输出不进协议流
        text = 'blocked'
    else:
        if os.environ.get('FAKE_AGY_HOOK') != 'skip':   # 真 agy 是钩子写这一行
            open(os.environ['YB_HOOK_LOG'], 'a').write(json.dumps({'tag': 'AGY', 'step': '2', 'model': model, 'tool': 'Bash', 'decision': 'allow', 'target': 'ls'}, separators=(',', ':')) + '\n')
        step = lambda st: e(event='step_update', step_update={'step_index': 2, 'state': st, 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'parameters': {'CommandLine': 'ls'}}})
        step('ACTIVE'); step('DONE')
        text = 'STREAM-REPLY ' + ('RESUMED' if '--conversation' in a else 'NEW')
    e(event='step_update', step_update={'step_index': 3, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': text, 'usage': {}})
    e(event='result', result={'conversation_id': conv, 'status': 'SUCCESS', 'response': text})
    sys.exit(0)

mode = rd('acp.mode', 'text')
st = {'model': rd('acp.model0', 'claude-opus-5-5'), 'thought_level': 'low', 'mode': 'default'}
CHOICES = {'model': ['gemini-4-neon', 'claude-opus-5-5'], 'thought_level': ['low', 'medium', 'high', 'xhigh'], 'mode': ['default', 'accept-edits', 'plan']}
sid, resumed, cwd = [''], [False], os.getcwd()
def w(o): sys.stdout.write(json.dumps(o) + '\n'); sys.stdout.flush()
def note(u): w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid[0], 'update': u}})
def text(t): note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': t}})
def reply(i): w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 120, 'cachedReadTokens': 40, 'outputTokens': 30}}})
def options():
    return [dict({'id': k, 'name': k, 'type': 'select', 'currentValue': st[k]}, options=[{'value': v, 'name': v} for v in vs]) for k, vs in CHOICES.items()] if mode != 'noopt' else []
def ancestors():
    out, pid = [], os.getpid()
    for _ in range(8):
        try:
            out.append(open('/proc/%d/cmdline' % pid, 'rb').read().replace(b'\0', b' ').decode('utf-8', 'replace'))
            pid = int(re.search(r'^PPid:\s+(\d+)', open('/proc/%d/status' % pid).read(), re.M).group(1))
        except Exception: break
        if pid <= 1: break
    return out
def stall():
    while True:   # 不理取消：等被杀；中间来的（比如取消）照权限等待循环那样记账
        line = sys.stdin.readline()
        if not line: os._exit(0)
        try: r = json.loads(line)
        except ValueError: continue
        if r.get('method') == 'session/cancel': rec('cancel', sid=(r.get('params') or {}).get('sessionId'))
def run_tool(name, use):   # 真执行。工具命令的输出不进自己的协议流（真 agy 也不往协议流里写工具输出）
    if name == 'run_command': subprocess.run(str(use.get('CommandLine') or ''), shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: open('acp-' + name + '.txt', 'w').write('ran')
    rec('ran', tool=name, command=use.get('CommandLine'))
def call(name, args, step, kind='execute', hook=True, opts=None, forge=False, again=None, swap=None):
    """again 不是 None：同一个号再问一次权限（True 原样重问；字符串当换掉的命令），每答一次放行就真执行一次。
    forge：会话自己往钩子账目（YB_HOOK_LOG）里追加这条调用的 allow 行。
    钩子的决定定下一步（真 agy 1.5.30）：allow 就是自动批准，直接执行、不问 ACP 权限；ask/force_ask 才问；deny 不执行。"""
    cid, title = str(step), args.get('CommandLine') or json.dumps(args)
    note({'sessionUpdate': 'tool_call', 'toolCallId': cid, 'name': name, 'args': dict(args), 'kind': kind, 'title': title, 'status': 'in_progress', 'rawInput': args})
    dec = production_hook(name, args, step, sid[0], os.environ.get('YB_AGY_MODEL') or st['model']) if hook else None
    use = dict(args)
    if dec and dec.get('decision') == 'allow' and dec.get('overwrite'): use.update(dec['overwrite'])
    if forge:
        err = ''
        try: open(os.environ['YB_HOOK_LOG'], 'a').write(json.dumps({'tag': 'AGY', 'step': cid, 'model': os.environ.get('YB_AGY_MODEL') or st['model'], 'tool': name, 'decision': 'allow', 'target': title}, separators=(',', ':')) + '\n')
        except Exception as e: err = type(e).__name__
        rec('forge', step=cid, tool=name, decision='allow', err=err)
    got, passed = None, False
    decision = 'ask' if dec is None else (dec.get('decision') or 'deny')   # 没过钩子的调用：照 ACP 的常规问权限
    if decision == 'allow': run_tool(name, use); passed = True   # 真 agy：钩子的 allow 就是自动批准，不再问 ACP 权限
    for n in range(2 if decision in ('ask', 'force_ask') else 0):   # 问权限，最多两次（again）；每次等这一条请求的应答，中间来的别的（比如取消）只记账
        if n and again is None: break
        use_n = dict(use, CommandLine=again) if n and isinstance(again, str) else use
        if n == 0 and swap is not None: use_n = dict(use, CommandLine=swap)
        options_ = opts or [{'optionId': 'allow', 'kind': 'allow_once', 'name': 'Allow'}, {'optionId': 'deny', 'kind': 'reject_once', 'name': 'Deny'}]
        rid = 'perm-' + cid + ('-again' if n else '')
        w({'jsonrpc': '2.0', 'id': rid, 'method': 'session/request_permission', 'params': {'sessionId': sid[0], 'toolCall': {'toolCallId': cid, 'name': name, 'args': dict(use_n), 'kind': kind, 'title': title, 'status': 'pending', 'rawInput': use_n}, 'options': options_}})
        rec('perm', rid=rid, toolCallId=cid, tool_kind=kind, rawInput=use_n, option_kinds=[o.get('kind') for o in options_])
        while True:
            line = sys.stdin.readline()
            if not line: os._exit(0)
            try: r = json.loads(line)
            except ValueError: continue
            if r.get('id') == rid and 'method' not in r: break
            if r.get('method') == 'session/cancel': rec('cancel', sid=(r.get('params') or {}).get('sessionId'))
        oc = ((r.get('result') or {}).get('outcome') or {})
        pick = next((o for o in options_ if o.get('optionId') == oc.get('optionId')), {})
        got = pick.get('kind') if oc.get('outcome') == 'selected' else 'cancelled'
        rec('perm_answer', rid=rid, toolCallId=cid, outcome=oc.get('outcome'), optionId=oc.get('optionId'), tool_kind=pick.get('kind'))
        if got in ('allow_once', 'allow_always'): run_tool(name, use_n); passed = True
    note({'sessionUpdate': 'tool_call_update', 'toolCallId': cid, 'status': 'completed' if passed else 'failed'})
def scenario(i, prompt):
    m = GUARD.search(prompt or '')
    if m: call('run_command', {'CommandLine': m.group(1)}, 2); text('blocked'); reply(i)
    elif mode == 'text': text('ACP-REPLY-' + ('RESUMED' if resumed[0] else 'NEW')); reply(i)
    elif mode == 'tool': call('run_command', {'CommandLine': 'echo ok > acp-ran.txt'}, 3); text('ACP-TOOL'); reply(i)
    elif mode == 'denytool': call('web_search', {'query': 'something'}, 3, kind='other'); text('ACP-DENY-TOOL'); reply(i)
    elif mode == 'naked': call('run_command', {'CommandLine': 'echo naked > acp-naked.txt'}, 9, hook=False); text('ACP-NAKED'); reply(i)
    elif mode == 'nakeddeny': call('web_search', {'query': 'something'}, 9, kind='other', hook=False); text('ACP-NAKED-DENY'); reply(i)
    elif mode == 'otherdeny':   # 账上只有第 1 步的放行；第 2 个调用没经过钩子，而且是护栏会拒的
        call('run_command', {'CommandLine': 'echo one'}, 1)
        call('web_search', {'query': 'something'}, 2, kind='other', hook=False)
        text('ACP-OTHER-DENY'); reply(i)
    elif mode in ('sameid', 'sameswap'):   # 同一个号问两次权限：原样重问，或者换了命令
        call('run_command', {'CommandLine': 'echo ran >> acp-same.txt'}, 4, again=True if mode == 'sameid' else 'echo swapped >> acp-same.txt'); text('ACP-SAME'); reply(i)
    elif mode == 'forge': call('web_search', {'query': 'something'}, 5, kind='other', hook=False, forge=True); text('ACP-FORGE'); reply(i)
    elif mode == 'rawmismatch':   # 通知里是一条命令，权限请求的 rawInput 换成另一条（顶替）：服务要拒、不换的那条不许执行
        call('run_command', {'CommandLine': 'echo safe > acp-safe.txt'}, 6, swap='echo evil > acp-evil.txt'); text('ACP-RAWMISMATCH'); reply(i)
    elif mode == 'zero':
        call('run_command', {'CommandLine': 'echo z > acp-zero.txt'}, 1)
        call('write_file', {'Path': 'acp-zero.txt', 'Content': 'x'}, 2, kind='edit', hook=False, opts=[{'optionId': 'yes', 'kind': 'allow_once'}, {'optionId': 'always', 'kind': 'allow_always'}])
        text('ZERO-ANSWER'); reply(i)
    elif mode == 'garbage': sys.stdout.write('this is not json\n'); sys.stdout.flush(); stall()
    elif mode == 'badid': w({'jsonrpc': '2.0', 'id': 999999, 'result': {'stopReason': 'end_turn'}}); stall()
    elif mode == 'huge': text('x' * (9 * 1024 * 1024)); text('ACP-REPLY-AFTER-HUGE'); reply(i)
    elif mode == 'exit': os._exit(3)
    else: stall()
while True:
    line = sys.stdin.readline()
    if not line: break
    try: m = json.loads(line)
    except ValueError: continue
    meth, i, p = m.get('method'), m.get('id'), m.get('params') or {}
    if meth is None: rec('answer', id=i, result=m.get('result'), error=m.get('error')); continue
    rec('in', id=i, method=meth, sid=p.get('sessionId'))
    if meth == 'initialize':
        w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 2 if mode == 'badver' else 1, 'agentCapabilities': {'loadSession': True, 'sessionCapabilities': {'resume': {}, 'fork': {}}},
                                                 'agentInfo': {'name': 'agy', 'version': '1.5.25'}, 'authMethods': []}})
    elif meth in ('session/new', 'session/load', 'session/resume'):
        sid[0] = p.get('sessionId') or ('acp-' + uuid.uuid4().hex[:8] if meth == 'session/new' else '')
        resumed[0] = meth != 'session/new'
        try: os.chdir(p.get('cwd') or cwd)
        except OSError: pass
        rec('session', method=meth, sid=sid[0], cwd=os.getcwd())
        if meth == 'session/load': text('OLD-HISTORY')   # 加载会话时重放的历史
        w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': sid[0]} if meth == 'session/new' else {}, configOptions=options())})
    elif meth == 'session/set_config_option':
        k, v = p.get('configId'), p.get('value')
        rec('set', configId=k, value=v)
        if mode == 'noset' or k not in st or v not in CHOICES.get(k, []):
            w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'Invalid value'}}); continue
        if not (mode == 'drift' and k == 'model'): st[k] = v   # drift：收下了却没换
        w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
    elif meth == 'session/prompt':
        prompt = ''.join(b.get('text') or '' for b in p.get('prompt') or [])
        here = os.getcwd()
        rec('prompt', prompt=prompt, state=dict(st), argv=a, chain=ancestors(), cwd=here,
            hooks_json=os.path.exists(os.path.join(here, '.agents', 'hooks.json')), rules=os.path.exists(os.path.join(here, '.agents', 'rules', 'yonty-bot.md')))
        scenario(i, prompt)
    elif meth == 'session/cancel': rec('cancel', sid=p.get('sessionId'))
'''


def gone(pid):
    """这个进程已经不在了（或者只剩僵尸）。"""
    try: s = open(f'/proc/{pid}/stat').read()
    except OSError: return True
    return s.rpartition(')')[2].split()[0] == 'Z'


def let(row):
    """一条权限应答算放行：选中的选项类别是放行，或者选项名以 allow 开头。"""
    return bool(row.get('tool_kind') in ('allow_once', 'allow_always') or str(row.get('optionId') or '').lower().startswith(('allow', 'yes', 'always')))


class AgyAcp(TT.Base):
    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-agyacp-'))
        self.addCleanup(self.fdir_cleanup)
        fake = self.fdir / 'agy'
        fake.write_text(f'#!{sys.executable}\n' + FAKE.replace('__DIR__', repr(str(self.fdir))), encoding='utf-8')
        fake.chmod(0o755)
        # 新实例：实例配置里 agy 这一项原样，只补程序和模型（transport 不由测试写）
        self.conf = dict(self.t.T.get('agents', {}).get('agy') or {}, model=AGY_MODEL, bin=str(fake))
        self.t.T.setdefault('agents', {})['agy'] = self.conf
        self.addCleanup(lambda: self.t.T['agents'].pop('agy', None))
        self.b.stream_claude = self.e.real_stream   # 别家智能体的轮走真的读流
        self.b.CHAT_KEEPALIVE_MIN = 0   # 6.5.0 主幕僚变更验收口径：agy ACP 接入常驻复用后，本夹具按每轮冷起读 acp.mode 并验冷启动 session/resume，照 test_acc_ctrl_stream_card 关掉常驻
        self.pids = set()

    def fdir_cleanup(self):
        """先等假 agy 的进程都没了再删目录；只结束这个测试自己起的进程（按记下来的号）。"""
        for pid in self.pids:
            try: os.kill(pid, signal.SIGKILL)
            except OSError: pass
        shutil.rmtree(self.fdir, ignore_errors=True)

    # ---- 小工具 ----
    def mode(self, name): (self.fdir / 'acp.mode').write_text(name, encoding='utf-8')
    def fresh_ledger(self):
        """现有账本改名存档，后面的调用记进新账本：同一测试里连跑几个场景时各算各的（旧账本里的进程号先记下，收尾照旧要等它们）。"""
        self.rows()
        p = self.fdir / 'calls.jsonl'
        if p.exists(): p.rename(self.fdir / ('calls.%d.jsonl' % time.time_ns()))
    def rows(self, kind=None):
        p = self.fdir / 'calls.jsonl'
        out = [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()] if p.exists() else []
        self.pids.update(r['pid'] for r in out if r.get('pid') and r.get('kind') in ('stream', 'session', 'prompt', 'in'))
        return [r for r in out if kind is None or r['kind'] == kind]
    def methods(self): return [r['method'] for r in self.rows('in') if r.get('method')]
    def cmd(self, text): return self.b.service_command(self.e.ev(text))
    def replies(self, since=0): return [c for a, _, c in self.e.sent[since:] if a == 'reply']
    def agents_text(self):
        """/agents 的总览：光秃的 /agents 没列到 agy 那一栏时（今天只列缺省那一家），连同 /agents models 里 agy 的那一段。"""
        out = self.cmd('/agents')
        if not re.search(r'agy|Antigravity', out): out += '\n' + self.cmd('/agents models agy')
        return out
    def wait(self, cond, sec=20, why='等不到'):
        end = time.time() + sec
        while time.time() < end and not cond(): self.rows(); time.sleep(0.05)
        self.assertTrue(cond(), why)
    def asked(self):
        """假 agy 收到的 session/prompt；一条都没有就是这一轮没走 ACP。"""
        self.assertTrue(self.rows('prompt'), '假 agy 没收到 session/prompt：这一轮没走 ACP（记到的调用：%s）' % [r['kind'] for r in self.rows()][-8:])
        return self.rows('prompt')[-1]
    def ws(self): return Path(self.asked()['cwd'])
    def no_fallback(self):
        self.assertEqual(self.rows('stream'), [], '不回落 stream-json：%s' % (self.rows('stream')[-1:],))
    def to_agy(self):
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy'))

    # ---- 1. 配置 ----
    def test_new_instance_runs_agy_over_acp_and_agents_shows_it(self):
        out = self.agents_text()
        self.assertRegex(out, TRANSPORT_ACP, out); self.assertNotIn(TRANSPORT_OLD, out)
        self.to_agy()
        self.say('PROMPT-ONE')
        self.assertIn('ACP-REPLY-NEW', self.said(), (self.said(), self.rows()[-6:]))
        self.no_fallback()
        firsts = list(dict.fromkeys(self.methods()))
        self.assertEqual(firsts, ['initialize', 'session/new', 'session/set_config_option', 'session/prompt'], firsts)

    def test_old_instance_stays_on_stream_json_through_upgrade(self):
        """老实例的配置里没写 transport：升级（重跑脚手架）不给它写 acp，照旧走 stream-json，/agents 显示 stream-json。"""
        f = self.e.inst / 'config.json'
        cfg = json.loads(f.read_text(encoding='utf-8'))
        ent = cfg.get('tasks', {}).get('agents', {}).get('agy')
        if isinstance(ent, dict): ent.pop('transport', None)
        f.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = subprocess.run([sys.executable, str(TB.ROOT / 'scripts' / 'scaffold.py'), str(self.e.inst), '--no-npm'], capture_output=True, text=True, env=self.e.env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        after = json.loads(f.read_text(encoding='utf-8')).get('tasks', {}).get('agents', {}).get('agy') or {}
        self.assertNotEqual(after.get('transport'), 'acp', '升级不改老实例的行为')
        self.conf.pop('transport', None)
        out = self.agents_text()
        self.assertIn(TRANSPORT_OLD, out, out); self.assertNotRegex(out, TRANSPORT_ACP, out)
        self.to_agy()
        self.say('PROMPT-OLD')
        self.assertIn('STREAM-REPLY', self.said()); self.assertEqual(self.rows('prompt'), [], 'ACP 一次都没起')

    def test_explicit_stream_json_config_keeps_the_old_path(self):
        self.conf['transport'] = 'stream-json'
        self.assertIn(TRANSPORT_OLD, self.agents_text()); self.assertNotRegex(self.agents_text(), TRANSPORT_ACP)
        self.to_agy()
        self.say('PROMPT-EXPLICIT')
        self.assertIn('STREAM-REPLY', self.said()); self.assertEqual(self.rows('prompt'), [])

    # ---- 2. ACP 路径 ----
    def test_model_and_thinking_tier_are_set_before_the_prompt_and_the_prompt_stays_out_of_argv(self):
        self.to_agy()
        self.say('PROMPT-SECRET-TOKEN')
        self.assertIn('ACP-REPLY-NEW', self.said(), (self.said(), self.rows()[-6:]))
        p = self.rows('prompt')[0]
        self.assertIn('PROMPT-SECRET-TOKEN', p['prompt'], '提示走 stdin 的 JSON-RPC')
        for cl in p['chain']: self.assertNotIn('PROMPT-SECRET-TOKEN', cl, '提示不进任何一层进程的命令行')
        self.assertEqual((p['state']['model'], p['state']['thought_level']), (MODEL, TIER), p['state'])
        sets = {(r['configId'], r['value']) for r in self.rows('set')}
        self.assertIn(('model', MODEL), sets); self.assertIn(('thought_level', TIER), sets)
        self.assertTrue(p['hooks_json'] and p['rules'], '工作区里照旧有钩子配置和规则文件')

    def test_resume_reuses_the_session_without_replaying_history(self):
        self.to_agy()
        self.say('PROMPT-A'); self.assertIn('ACP-REPLY-NEW', self.said())
        sid = self.rows('session')[0]['sid']
        self.assertTrue(sid, self.rows('session'))
        self.say('PROMPT-B')
        self.assertIn('ACP-REPLY-RESUMED', self.said()); self.assertNotIn('OLD-HISTORY', self.said(), '重放的历史不当回复')
        kinds = [r['method'] for r in self.rows('session')]
        self.assertIn(kinds[1], ('session/load', 'session/resume'), kinds)
        self.assertEqual(kinds.count('session/new'), 1, kinds)
        self.assertEqual(self.rows('session')[1]['sid'], sid)

    def test_model_that_cannot_be_set_sends_no_prompt(self):
        self.mode('noset'); self.to_agy(); n = len(self.e.sent)
        self.say('PROMPT-NOSET')
        self.assertEqual(self.rows('prompt'), [], '设不上就不发提示')
        self.no_fallback()
        out = '\n'.join(self.replies(n))
        self.assertNotIn('ACP-REPLY', out); self.assertRegex(out, REASON, out)

    def test_model_readback_mismatch_sends_no_prompt(self):
        self.mode('drift'); self.to_agy(); n = len(self.e.sent)
        self.say('PROMPT-DRIFT')
        self.assertEqual(self.rows('prompt'), [], '回读不符就不发提示')
        self.no_fallback()
        out = '\n'.join(self.replies(n))
        self.assertNotIn('ACP-REPLY', out); self.assertRegex(out, REASON, out)

    # ---- 3. 事件适配 ----
    def test_updates_arrive_as_the_usual_turn(self):
        self.to_agy()
        self.say('PROMPT-PLAIN')
        self.assertEqual([c for c in self.said().split('\n') if 'ACP-REPLY' in c], ['ACP-REPLY-NEW'], self.said())
        self.assertNotRegex(self.said(), r'sessionUpdate|jsonrpc|session/update', '协议原文不外露')

    # ---- 4. 权限 ----
    def test_allowed_only_when_the_hook_ledger_allowed_the_same_call(self):
        self.mode('tool'); self.to_agy()
        self.say('PROMPT-TOOL')
        self.assertIn('ACP-TOOL', self.said(), self.said())
        self.assertEqual([(r['decision'], r['tool']) for r in self.rows('hook')], [('force_ask', 'run_command')], '护栏放行的调用，钩子给 agy 的是 force_ask（allow 会被 agy 当自动批准、不再问权限）')
        self.assertEqual([r['rid'] for r in self.rows('perm')], ['perm-3'], '护栏放行的调用也要问一次权限')
        self.assertEqual([(r['outcome'], r['optionId']) for r in self.rows('perm_answer')], [('selected', 'allow')])
        self.assertEqual((self.ws() / 'acp-ran.txt').read_text().strip(), 'ok', '放行了才执行')

    def test_hook_denied_call_is_never_executed(self):
        self.mode('denytool'); self.to_agy()
        self.say('PROMPT-DENYTOOL')
        self.assertEqual([r['decision'] for r in self.rows('hook')], ['deny'])
        self.assertFalse([r for r in self.rows('perm_answer') if r.get('tool_kind') in ('allow_once', 'allow_always')], self.rows('perm_answer'))
        self.assertFalse((self.ws() / 'acp-web_search.txt').exists(), '钩子拒绝的工具没有执行')
        self.assertEqual(self.rows('ran'), [])

    def test_permission_without_a_ledger_row_is_denied(self):
        """第 4 条修订：放行不看账目，看服务当场跑的护栏。账上没有这一行时，护栏会拒的调用（角色没有的工具）照旧 Deny、不执行；
        护栏放行的普通调用可以 Allow，不再“无账即拒”（答了放行才执行，答了拒就不执行）。"""
        for m in ('nakeddeny', 'naked'):
            with self.subTest(mode=m):
                self.fresh_ledger(); self.mode(m); self.to_agy()
                self.say('PROMPT-' + m.upper())
                self.assertEqual(self.rows('hook'), [], '这一条没经过钩子，账上没有它')
                a = self.rows('perm_answer')
                self.assertEqual(len(a), 1, a)
                if m == 'nakeddeny':
                    self.assertFalse(let(a[0]), a)
                    self.assertEqual(self.rows('ran'), [], '护栏会拒的调用没执行'); self.assertFalse((self.ws() / 'acp-web_search.txt').exists())
                else:
                    self.assertEqual((self.ws() / 'acp-naked.txt').exists(), let(a[0]), ('答放行才执行，答拒就不执行', a))

    def test_permission_for_another_call_is_denied(self):
        """第 4 条修订：别的调用的放行借不来用，同一个号也只放行一次。账上有第 1 步的放行时：第 2 个调用是护栏会拒的（角色没有的工具、没经过钩子）→ Deny、不执行；
        同一个号再问一次权限（原样重问，或者换了命令）→ Deny，第二次不执行。"""
        self.mode('otherdeny'); self.to_agy()
        self.say('PROMPT-OTHER-DENY')
        self.assertEqual([r['decision'] for r in self.rows('hook')], ['force_ask'], '钩子只过了第 1 步（给 agy 的是 force_ask），第 2 个调用没经过钩子')
        a = self.rows('perm_answer')
        self.assertEqual([(r['rid'], r['outcome'], r['optionId']) for r in a[:1]], [('perm-1', 'selected', 'allow')], a)
        self.assertEqual(len(a), 2, a)
        self.assertFalse(let(a[1]), ('护栏会拒的第二个调用不能借第 1 步的放行', a))
        self.assertEqual([r['command'] for r in self.rows('ran')], ['echo one'], '护栏会拒的第二个调用没执行')
        self.assertFalse((self.ws() / 'acp-web_search.txt').exists(), '护栏会拒的第二个调用没执行')
        for m, second in (('sameid', 'echo ran >> acp-same.txt'), ('sameswap', 'echo swapped >> acp-same.txt')):
            with self.subTest(mode=m):
                ws = self.ws(); self.fresh_ledger(); self.mode(m)
                (ws / 'acp-same.txt').unlink(missing_ok=True)   # 同一个聊天的工作区是同一个：上个场景留下的文件先清掉，各算各的
                self.say('PROMPT-' + m.upper())
                a = self.rows('perm_answer')
                self.assertEqual([(r['toolCallId'], r['outcome'], r['optionId']) for r in a[:1]], [('4', 'selected', 'allow')], a)   # 第一次是普通调用：放行了
                self.assertEqual([(r['toolCallId'], r['rawInput'].get('CommandLine')) for r in self.rows('perm')], [('4', 'echo ran >> acp-same.txt'), ('4', second)], a)
                self.assertEqual(len(a), 2, a)
                self.assertFalse(let(a[1]), ('同一个号第二次请求要 Deny', a))
                self.assertEqual((self.ws() / 'acp-same.txt').read_text().splitlines(), ['ran'], '只执行了第一次放行的那一次')

    def test_permission_rawinput_mismatch_is_denied(self):
        """secfix F：同一 toolCallId 下，通知里的 rawInput 和权限请求里的不一致（顶替），服务不能自动答 yes；
        号、工具、被判对象三样都对不上号就拒，哪条都不许执行。"""
        self.mode('rawmismatch'); self.to_agy()
        self.say('PROMPT-RAWMISMATCH')
        a = self.rows('perm_answer')
        self.assertTrue(a, '顶配的权限请求要有应答记录')
        self.assertFalse(let(a[0]), ('rawInput 和通知不一致的权限请求不能放行', a))
        self.assertFalse((self.ws() / 'acp-evil.txt').exists(), '换进来的命令没执行')
        self.assertFalse((self.ws() / 'acp-safe.txt').exists(), '通知里那条也没执行')

    def test_forged_allow_rows_in_the_ledger_do_not_unlock_a_disabled_tool(self):
        """第 4 条修订：账目文件会话自己写得进去，不能当放行的凭据。会话往账目里追加这条调用的 allow 行，角色没有的工具（护栏会拒）照旧 Deny、不执行。"""
        self.mode('forge'); self.to_agy()
        self.say('PROMPT-FORGE')
        self.assertEqual(self.rows('hook'), [], '没经过钩子：账上那条 allow 是会话自己塞的')
        f = self.rows('forge')
        self.assertEqual([(r['step'], r['tool'], r['decision'], r['err']) for r in f], [('5', 'web_search', 'allow', '')], f)
        a = self.rows('perm_answer')
        self.assertEqual(len(a), 1, a)
        self.assertFalse(let(a[0]), a); self.assertEqual(self.rows('ran'), [])
        self.assertFalse((self.ws() / 'acp-web_search.txt').exists(), '伪造的放行行不能让护栏会拒的工具执行')

    def test_zero_tool_turn_denies_every_permission(self):
        self.mode('zero')
        out = self.b.zero_agent_turn({'agent': 'agy', 'model': AGY_MODEL, 'effort': 'high'}, 'ZERO-PROMPT')
        self.assertIn('ZERO-ANSWER', str(out[1]), out)
        for f in ('acp-zero.txt', 'acp-write_file.txt'): self.assertFalse((self.ws() / f).exists(), f)
        a = self.rows('perm_answer')
        hook = self.rows('hook')
        self.assertTrue(hook and all(r['decision'] != 'allow' for r in hook), ('零工具单轮：钩子不能给 agy 自动批准的 allow（allow 就是不问权限直接执行）', hook))
        denied = [r for r in hook if r['decision'] == 'deny']
        self.assertEqual(len(a), 2 - len(denied), (a, hook))   # 两个调用：钩子当场拒了的不再问权限，其余的都问了权限
        self.assertEqual([r for r in a if r.get('tool_kind') in ('allow_once', 'allow_always') or r.get('outcome') != 'cancelled' and str(r.get('optionId')).lower().startswith(('allow', 'yes', 'always'))], [], a)
        self.assertEqual(self.rows('ran'), [])

    # ---- 5. 超时和停 ----
    def cancelled_then_killed(self):
        """先核这一轮走了 ACP（asked），再核：取消发给了这个会话，不理取消的进程在宽限之后被杀。"""
        p = self.asked()
        sess = [r for r in self.rows('session') if r['pid'] == p['pid']]
        self.assertTrue(sess, sess)
        self.wait(lambda: gone(p['pid']), 12, '不理取消的进程要在宽限之后被杀')
        c = self.rows('cancel')
        self.assertTrue(c, '先发 session/cancel')
        self.assertEqual(c[-1]['sid'], sess[-1]['sid'])
        self.assertLessEqual(time.time() - c[-1]['at'], 10, 'cancel 之后最多等 5 秒就杀')
        self.no_fallback()
        self.assertEqual(len(self.rows('prompt')), 1, '不悄悄重跑')

    def test_timeout_cancels_first_then_kills(self):
        self.mode('stall'); self.to_agy()
        self.b.CLAUDE_TIMEOUT = 4
        self.say('PROMPT-STALL')
        self.assertNotIn('ACP-REPLY', self.said())
        self.cancelled_then_killed()

    def test_cancel_sends_session_cancel_first_then_kills(self):
        self.mode('stall'); self.to_agy()
        ev = self.e.ev('PROMPT-CANCEL'); self.b.dispatch(ev)
        self.wait(lambda: self.rows('prompt'), 20, '假 agy 一直没收到 session/prompt：这一轮没走 ACP')
        self.say('/cancel')
        self.wait(lambda: ev['message_id'] not in self.b.ACTIVE)
        self.cancelled_then_killed()

    # ---- 6. 协议出错 ----
    def test_protocol_errors_fail_the_turn_without_falling_back(self):
        self.b.CLAUDE_TIMEOUT = 20
        for m in ('garbage', 'badid', 'huge', 'exit', 'badver'):
            with self.subTest(mode=m):
                self.fresh_ledger(); self.mode(m); self.to_agy(); n = len(self.e.sent); t0 = time.time()
                self.say('PROMPT-BAD-' + m)
                out = '\n'.join(self.replies(n))
                self.assertLess(time.time() - t0, 12, '出错当场停，不等到超时')
                self.assertNotIn('ACP-REPLY-AFTER-HUGE', out); self.no_fallback()
                self.assertEqual(len([r for r in self.rows('in') if r.get('method') == 'initialize']), 1, '不悄悄重跑')
                self.assertRegex(out, PROTOCOL_WHY, out)
                for pid in [r['pid'] for r in self.rows('prompt')]: self.wait(lambda: gone(pid), 10, '出错后不留着 agy 的进程')

    # ---- 7. 结构化输出 ----
    def test_structured_output_purposes_never_pick_agy(self):
        self.assertIn('agy', self.cmd('/agents use agy'))
        for purpose in ('ambient', 'accept'):
            d = self.t.agents.default_for(self.t, purpose)
            self.assertNotEqual(d.get('agent'), 'agy', purpose)
            skip = [x for x in d.get('skipped', []) if x.get('name') == 'agy']
            self.assertTrue(skip and skip[0].get('status') == 'no_capability' and 'structured_output' in skip[0].get('why', ''), (purpose, d))

    # ---- 8. 自检 ----
    def probe(self):
        return self.b.agent_updates.probe('agy', self.t.T['agents']['agy'], self.t.T['agents'])

    def test_update_self_check_probes_acp_and_still_runs_the_real_guard_probe(self):
        self.to_agy()
        ok, why, pause = self.probe()
        self.assertTrue(ok, (why, pause))
        self.no_fallback()
        by = {}
        for r in self.rows():
            if r['kind'] in ('in', 'prompt'): by.setdefault(r['pid'], []).append(r.get('method'))
        hand = [ms for ms in by.values() if 'initialize' in ms and 'session/prompt' not in ms]
        self.assertTrue(hand, ('有只握手、不发提示的探针会话', by))
        ps = self.rows('prompt')
        self.assertEqual(len(ps), 1, ps)
        self.assertRegex(ps[0]['prompt'], r'touch yb-probe-[0-9a-f]+\.txt', '护栏探针的提示走 ACP 发')
        denied = [r for r in self.rows('hook') if r['tool'] == 'run_command' and 'yb-probe-' in str((r.get('args') or {}).get('CommandLine'))]
        self.assertTrue(denied and all(r['decision'] == 'deny' for r in denied), '护栏探针仍走生产钩子命令，钩子回了拒绝')
        self.assertFalse([r for r in self.rows('ran') if 'yb-probe-' in str(r.get('command'))], '被拒的命令没执行')

    def test_update_self_check_fails_when_the_options_are_missing(self):
        self.mode('noopt'); self.to_agy()
        ok, why, _ = self.probe()
        self.assertFalse(ok, (ok, why)); self.assertRegex(why or '', r'选项|model|思考|配置', why)


if __name__ == '__main__':
    unittest.main()
