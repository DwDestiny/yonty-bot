"""主控换成 agy（3.31）、Pi 和 Devin（3.33）：服务给每个会话建工作区写钩子和守则，提示走标准输入，续接用 --conversation，
每一步都要经过护栏钩子，没经过就停、告诉主人怎么换回（对主人说“你”，对同事说主人的名字）；旁听留在 Claude。
已经在用的主控规则文件装不下时那一轮说清、不悄悄换回 Claude；启动先查一遍；复盘、旁听的零工具单轮开工前也核对；假 agy 照真 agy 的办法按字节截到 24KB 读规则文件，记下读到了什么。

Input:  test_team 的临时实例；一个假的 agy（按官方无头模式的 stream-json 出事件，记下命令行和标准输入）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_team as TT  # noqa: E402
from test_agents import FAKE_PI, FAKE_DEVIN, PI_MODEL, DEVIN_MODEL  # noqa: E402

FAKE_AGY = r'''#!/usr/bin/env python3
import json, os, sys, uuid
a = sys.argv[1:]
line = sys.stdin.readline()
open(os.environ["FAKE_AGY_LOG"], "a").write(json.dumps({"argv": a, "stdin": line, "cwd": os.getcwd(), "hook_log": os.environ.get("YB_HOOK_LOG")}) + "\n")
conv = a[a.index("--conversation") + 1] if "--conversation" in a else "conv-" + uuid.uuid4().hex[:6]
model = a[a.index("--model") + 1]
e = lambda **k: print(json.dumps(k), flush=True)
e(event="init", init={"model": model}, conversation_id=conv)
if os.environ.get("FAKE_AGY_HOOK") != "skip":
    row = {"tag": "AGY", "step": "2", "model": model, "tool": "Bash", "decision": "allow", "target": cl if 'cl' in globals() else ""}
    open(os.environ["YB_HOOK_LOG"], "a").write(json.dumps(row, separators=(",", ":")) + "\n")   # 真 agy 是钩子写这一行
msg = json.loads(line)["message"]["content"]
cl = "ls"
if "DO-HANDOFF" in msg:   # 主控这一轮真的跑 tasks.py handoff（走身份套接字）
    cl = "python3 " + os.path.join(os.path.dirname(os.environ["FCB_CONFIG"]), "tasks.py") + " handoff --project proj --title 处理事项"
step = lambda st: e(event="step_update", step_update={"step_index": 2, "state": st, "step_type": "tool", "tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": cl}}})
step("ACTIVE")
if cl != "ls":
    import subprocess, time; time.sleep(0.5)
    r = subprocess.run(cl.split(), input="主人要修登录页，边界：不碰后端", capture_output=True, text=True)
    open(os.environ["FAKE_AGY_LOG"], "a").write(json.dumps({"ran": cl, "out": r.stdout + r.stderr}) + "\n")
step("DONE")
text = "AGY-REPLY " + ("SECOND" if "--conversation" in a else "FIRST")
e(event="step_update", step_update={"step_index": 3, "state": "DONE", "step_type": "agent_response", "text_delta": text, "usage": {}})
e(event="result", result={"conversation_id": conv, "status": "SUCCESS", "response": text})
'''

# 真实 agy 的截断看不到（服务超限就不开工）：假 agy 照它的办法读规则文件——按字节截到 24KB，再记下读到了什么
CUT_BLOCK = r'''
_rf = os.path.join(os.getcwd(), ".agents", "rules", "yonty-bot.md")
_raw = open(_rf, "rb").read() if os.path.exists(_rf) else b""
_cut = _raw[:24576]
_read = _cut.decode("utf-8", "replace")
open(os.environ["FAKE_AGY_LOG"], "a").write(json.dumps({"kind": "rules", "file_bytes": len(_raw), "read_bytes": len(_cut), "truncated": len(_raw) > len(_cut),
    "headings": [l[3:].strip() for l in _read.split("\n") if l.startswith("## ")]}, ensure_ascii=False) + "\n")
'''
FAKE_AGY_CUT = FAKE_AGY.replace("line = sys.stdin.readline()\n", "line = sys.stdin.readline()\n" + CUT_BLOCK, 1)


class AgyChat(TT.Base):
    def setUp(self):
        super().setUp()
        fake = self.e.home / 'fake-agy'; fake.write_text(FAKE_AGY); fake.chmod(0o755)
        self.log = self.e.home / 'agy.log'
        os.environ['FAKE_AGY_LOG'] = str(self.log); self.addCleanup(lambda: os.environ.pop('FAKE_AGY_LOG', None))
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'm1', 'bin': str(fake)}
        self.addCleanup(lambda: self.t.T['agents'].pop('agy', None))
        self.b.stream_claude = self.e.real_stream   # 别家智能体的轮走真的读流

    def calls(self): return [x for x in self.all() if 'argv' in x]
    def all(self): return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
    def cmd(self, text): return self.b.service_command(self.e.ev(text))

    def test_ctrl_on_agy_end_to_end(self):
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy high'))
        self.say('你好')
        lg = self.e.inst / 'logs' / 'bridge.log'
        self.assertIn('AGY-REPLY FIRST', self.said(), (lg.read_text()[-3000:] if lg.exists() else 'nolog', self.calls()))
        c = self.calls()[-1]
        self.assertNotIn('你好', ' '.join(c['argv']))                          # 提示不进命令行
        self.assertIn('你好', json.loads(c['stdin'])['message']['content'])
        a = c['argv']
        self.assertEqual(a[a.index('--model') + 1], 'm1'); self.assertEqual(a[a.index('--effort') + 1], 'high')
        self.assertIn('--input-format', a); self.assertNotIn('--conversation', a)
        ws = Path(c['cwd'])
        self.assertTrue((ws / '.agents' / 'hooks.json').exists())
        self.assertIn('trigger: always_on', (ws / '.agents' / 'rules' / 'yonty-bot.md').read_text())
        self.assertEqual(ws.parent.name, 'chat-ws')
        self.say('再说一句')
        self.assertIn('AGY-REPLY SECOND', self.said())
        a = self.calls()[-1]['argv']; self.assertIn('--conversation', a)
        self.cmd('/model 主控 claude'); n = len(self.e.streams)
        self.b.stream_claude = lambda cmd, prompt, env, on_extra=None, feed=None, cwd=None: (self.e.streams.append({'cmd': cmd}) or ({'result': 'CLAUDE-BACK', 'session_id': 's1', 'usage': {}}, 'CLAUDE-BACK', 0, ''))
        self.say('回来了吗')
        cl = self.e.streams[n]['cmd']
        self.assertIn('--session-id', cl); self.assertNotIn('--resume', cl)   # 换回 Claude：开新会话

    def test_ctrl_hands_off_on_agy(self):
        """主控（agy）真的跑 tasks.py handoff（走身份套接字）：主人的原话直达主负责人，主控的备注是署名主控的留言；主控这一轮在 agy 上跑，只起这一个 agy 进程。"""
        srv = self.b.ident_start(); self.addCleanup(srv.close)
        self.cmd('/model 主控 agy')
        self.say('DO-HANDOFF 登录页的事交给 proj')
        ran = [x for x in self.all() if 'ran' in x]
        self.assertTrue(ran and '"ok": true' in ran[0]['out'], (ran, self.all()))
        self.assertEqual(len(self.calls()), 1, '只有主控这一轮跑在 agy 上，成员那一轮不是 agy')
        lead = self.t.members.lead_of(self.t._me(), 'proj')['name']
        items = [x for t in self.t.all_tasks() if t.get('member') == lead for x in self.t.inbox_items(t['id'])]
        self.assertEqual([(x['text'], x['owner']) for x in items if x['kind'] == '指令'], [('DO-HANDOFF 登录页的事交给 proj', True)])
        self.assertEqual([(x['text'], x['who'], x['owner']) for x in items if x['kind'] == '留言'], [('主人要修登录页，边界：不碰后端', '主控', False)])

    def test_unhooked_step_stops_and_says_how_to_switch_back(self):
        self.cmd('/model 主控 agy')
        os.environ['FAKE_AGY_HOOK'] = 'skip'; self.addCleanup(lambda: os.environ.pop('FAKE_AGY_HOOK', None))
        self.say('你好')
        out = self.said()
        self.assertNotIn('AGY-REPLY', out)
        self.assertIn('护栏钩子', out); self.assertIn('/model 主控 claude', out)

    def test_foreign_agy_config_refused(self):
        self.cmd('/model 主控 agy')
        ws = Path(self.b.chat_ws(self.b.session_key(self.e.ev('x'))))
        (ws / '.agents').mkdir(exist_ok=True); (ws / '.agents' / 'hooks.json').write_text('{"x": {"enabled": false}}')
        self.say('你好')
        self.assertIn('不是服务写的', self.said()); self.assertEqual(self.calls(), [])
        self.assertTrue(list(ws.parent.glob(ws.name + '.bad-*')))          # 被改过的工作区挪开留证
        self.say('再来')                                                     # 下一条换新工作区，照常跑
        self.assertIn('AGY-REPLY FIRST', self.said())
        self.assertNotIn('"x"', (ws / '.agents' / 'hooks.json').read_text())       # 新工作区里是服务写的钩子

    def test_ambient_claude_tier_unaffected(self):
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy high'))
        self.assertEqual(self.b.chat_tier(), [])           # 旁听还是 Claude，不带 agy 的模型名

    def test_switch_refused_when_not_configured(self):
        self.t.T['agents'].pop('agy')
        out = self.cmd('/model 主控 agy')
        self.assertIn('没装', out); self.assertIn('先不换', out)   # 自动发现后：没配等于 PATH 里找，找不到就是没装
        self.assertEqual(self.t.runtime('ctrl')['agent'], '')

    def pad(self, lines=1500):
        """主人往守则末尾加一大节：主控给 agy 的规则文件超过 24KB。返回原守则。"""
        f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        f.write_text(base + '\n## 主人自己加的\n\n' + '- 很长的一条\n' * lines, encoding='utf-8'); return base

    def test_in_use_controller_over_limit_is_told_and_stays(self):
        """已经在用 agy 当主控，主人后来把守则加长了：那一轮回复说清为什么、怎么办，对主人说“你”；不悄悄换回 Claude。精简回去接着能用。"""
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy'))
        base = self.pad()
        self.say('你好')
        out = self.said()
        for w in ('没开工', '超过 agy 的', '24KB', '“主人自己加的”', 'tasks.py docs 主控', '你发 /model 主控 claude'): self.assertIn(w, out, w)
        self.assertNotIn('AGY-REPLY', out); self.assertNotIn(f'{self.b.OWNER_NAME}发', out, '对主人不说主人的名字')
        self.assertEqual(self.calls(), [], 'agy 没起')
        self.assertFalse(self.e.fake_state.exists() and list(self.e.fake_state.glob('call*.json')), '没有悄悄换回 Claude')
        self.assertEqual(self.t.runtime('ctrl')['agent'], 'agy', '主控照旧')
        self.assertIn('规则文件', '\n'.join(d['why'] for d in self.e.decisions() if d['kind'] == '别家智能体停下'))
        self.assertIn('注意：', self.cmd('/status')); self.assertIn('超过 agy 的', self.cmd('/status'))
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        self.say('精简好了'); self.assertIn('AGY-REPLY FIRST', self.said())

    def test_how_to_switch_back_says_you_to_the_owner_and_the_name_to_others(self):
        """同一句“怎么换回去”：在主人私聊里对主人说“你”，在同事那边说主人的名字——谁该去发一目了然。"""
        self.cmd('/model 主控 agy')
        os.environ['FAKE_AGY_HOOK'] = 'skip'; self.addCleanup(lambda: os.environ.pop('FAKE_AGY_HOOK', None))
        self.say('你好')
        out = self.said()
        self.assertIn('你发 /model 主控 claude', out); self.assertNotIn(f'{self.b.OWNER_NAME}发', out)
        self.say('同事来问', sender=A.MATE)
        out = [c for a, _, c in self.e.sent if a == 'reply'][-1]   # 只看回给同事的这一句
        self.assertIn('主人发 /model 主控 claude', out); self.assertNotIn(f'{self.b.OWNER_NAME}发', out); self.assertNotIn('你发 /model', out)

    def test_zero_tool_turn_checks_the_rules_before_it_starts(self):
        """复盘、旁听共用的零工具单轮：开工前跟主控对话轮一样核对规则文件（同一份主控聊天的规则），装不下就不起 agy，适配器的开工入口都不走到。"""
        self.cmd('/model 主控 agy')
        f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        f.write_text(base + '\n## 主人自己加的\n\n' + '- 很长的一条\n' * 1500, encoding='utf-8')
        reached = []; Agy = self.t.agents.Agy; orig = Agy.zero_chat
        Agy.zero_chat = lambda ag, *a, **k: reached.append(1) or orig(ag, *a, **k); self.addCleanup(setattr, Agy, 'zero_chat', orig)
        with self.assertRaises(RuntimeError) as cm:
            self.b.zero_agent_turn({'agent': 'agy', 'model': 'm1', 'effort': 'high'}, '复盘材料')
        self.assertIn('超过 agy 的', str(cm.exception))
        self.assertEqual(reached, [], '核对在开工之前：装不下就连适配器的开工入口都不走（不是等它写工作区时才拦）')
        self.assertEqual(self.calls(), [], '装不下就不起 agy')
        f.write_text(base, encoding='utf-8')
        self.assertTrue(self.b.zero_agent_turn({'agent': 'agy', 'model': 'm1', 'effort': 'high'}, '复盘材料')[1])

    def test_startup_check_tells_the_owner_once(self):
        """启动体检：在用的主控规则文件装不下，先私聊主人一次（为什么、怎么办），不悄悄换智能体；同一句话不重复发。"""
        self.cmd('/model 主控 agy'); base = self.pad()
        said = []; self.b.owner_say = lambda text: said.append(text) or True
        self.b.startup_check()
        self.assertEqual(len(said), 1, said)
        for w in ('启动体检', '主控现在是 Antigravity', '超过 agy 的', '你发 /model 主控 claude'): self.assertIn(w, said[0], w)
        self.assertNotIn(f'{self.b.OWNER_NAME}发', said[0])
        self.b.startup_check(); self.assertEqual(len(said), 1, '同一句话不重复发')
        self.assertEqual(self.t.runtime('ctrl')['agent'], 'agy', '不悄悄换智能体')
        Path(self.t.RULES).write_text(base, encoding='utf-8'); self.b.startup_check(); self.assertEqual(len(said), 1, '装得下就不说')
        self.pad(1600); self.b.startup_check(); self.assertEqual(len(said), 2, '变了再说一次')


class AgyTruncation(TT.Base):
    """真实 agy 的截断看不到（服务超限就不开工），用假 agy 照它的办法读规则文件：按字节截到 24KB，记下读到了什么。"""
    def setUp(self):
        super().setUp()
        fake = self.e.home / 'fake-agy'; fake.write_text(FAKE_AGY_CUT); fake.chmod(0o755)
        self.fake = fake
        self.log = self.e.home / 'agy.log'
        os.environ['FAKE_AGY_LOG'] = str(self.log); self.addCleanup(lambda: os.environ.pop('FAKE_AGY_LOG', None))
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'm1', 'bin': str(fake), 'repos': ['*']}
        self.addCleanup(lambda: self.t.T['agents'].pop('agy', None))
        self.b.stream_claude = self.e.real_stream

    def rows(self): return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
    def cmd(self, text): return self.b.service_command(self.e.ev(text))

    def run_fake(self, ws, body):
        """在 ws 里放一份规则文件，直接起假 agy 读它（服务不给超限的文件，这里手工放它“本来会写”的那一份）。"""
        (ws / '.agents' / 'rules').mkdir(parents=True); (ws / '.agents' / 'rules' / 'yonty-bot.md').write_bytes(body)
        r = subprocess.run([str(self.fake), '--input-format', 'stream-json', '--output-format', 'stream-json', '--model', 'm1'],
                           input=json.dumps({"event": "user", "message": {"content": "hi"}}) + '\n', capture_output=True, text=True, cwd=str(ws),
                           env=dict(os.environ, YB_HOOK_LOG=str(ws / 'hook.log')), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [x for x in self.rows() if x.get('kind') == 'rules'][-1]   # 这一次的（前一次的也留在账里）

    def test_default_instance_is_read_whole_with_hard_rules(self):
        """默认实例：agy 读到的是整份规则文件（没截断），不到 22KB，隐私和安全这些硬规矩都在、排在别的节前面。"""
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy'))
        self.say('你好')
        row = next(x for x in self.rows() if x.get('kind') == 'rules')
        rs = self.t.rules_size
        self.assertFalse(row['truncated']); self.assertLessEqual(row['file_bytes'], rs.TEMPLATE_MAX, row)
        heads = row['headings']
        for h in ('安全底线', '红线：私下的东西不外露', '你是主控', '怎么回', '办事的命令', '分发'): self.assertIn(h, heads, h)
        self.assertLess(heads.index('安全底线'), heads.index('你是主控'), '硬规矩排在前面')
        self.assertIn('AGY-REPLY FIRST', self.said())

    def test_what_a_truncated_file_would_lose(self):
        """守则超长时假 agy 只读到前 24KB：硬规矩排在前面的那份，硬规矩还在；守则原样顺序（硬规矩在最后）的那份，“安全底线”被截掉。
        服务两种都不让它发生：超限就不开工（/model 就拒，已在用的那一轮说清）。"""
        rs, ag = self.t.rules_size, self.t.agents
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy'))   # 没加之前换得好
        f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        f.write_text(base.replace('## 分发', '## 主人加的办法笔记\n\n' + '- 很长的一条\n' * 800 + '\n## 分发'), encoding='utf-8')
        big = f.read_text(encoding='utf-8')
        self.say('你好'); self.assertIn('没开工', self.said())   # 已在用的：那一轮说清，不起 agy
        f.write_text(base, encoding='utf-8'); self.cmd('/model 主控 claude'); f.write_text(big, encoding='utf-8')
        self.assertIn('先不换', self.cmd('/model 主控 agy'))     # 还没换的：当场拒
        self.assertEqual([x for x in self.rows() if 'argv' in x], [], '服务没让假 agy 读超限的文件')
        layered = rs.join_chat(self.t.charter(), self.t.overview(), big)                 # 服务拼的那一份：硬规矩的节在前
        plain = rs.join_chat(self.t.charter(), self.t.overview(), '').rstrip() + '\n\n' + big.rstrip() + '\n'   # 同样几段，守则原样的顺序
        self.assertEqual(rs.size(layered, ag.Agy), rs.size(plain, ag.Agy))
        got = {name: self.run_fake(self.e.home / ('ws-' + name), ag.AGY_RULES_HEAD.encode() + text.encode('utf-8')) for name, text in (('layered', layered), ('plain', plain))}
        for row in got.values():
            self.assertTrue(row['truncated']); self.assertGreater(row['file_bytes'], ag.AGY_RULES_MAX); self.assertEqual(row['read_bytes'], ag.AGY_RULES_MAX)
        self.assertIn('安全底线', got['layered']['headings']); self.assertIn('红线：私下的东西不外露', got['layered']['headings'])
        self.assertNotIn('安全底线', got['plain']['headings'], '不分层时硬规矩被截掉')



class OtherChat(TT.Base):
    """主控换成 Pi、Devin：不进沙箱，靠护栏；续接用同一个会话号；每一步都要经过护栏。"""
    def setUp(self):
        super().setUp()
        d = self.e.home / 'fake-bin'; d.mkdir(exist_ok=True)
        for n, src in (('pi', FAKE_PI), ('devin', FAKE_DEVIN)):
            f = d / n; f.write_text(f'#!{sys.executable}\n' + src); f.chmod(0o755)
        self.rec = {n: self.e.home / f'{n}.jsonl' for n in ('pi', 'devin')}
        os.environ.update(FCB_PI_REC=str(self.rec['pi']), FCB_DEVIN_REC=str(self.rec['devin']))
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_PI_REC', 'FCB_DEVIN_REC', 'FCB_MODE')])
        self.t.T.setdefault('agents', {}).update(pi={'bin': str(d / 'pi'), 'model': PI_MODEL, 'providers': {'og': {'baseUrl': 'http://127.0.0.1:9'}}},
                                                 devin={'bin': str(d / 'devin'), 'model': DEVIN_MODEL})
        self.addCleanup(lambda: [self.t.T['agents'].pop(k, None) for k in ('pi', 'devin')])
        self.b.stream_claude = self.e.real_stream

    def calls(self, n): return [json.loads(x) for x in self.rec[n].read_text().splitlines()] if self.rec[n].exists() else []
    def cmd(self, text): return self.b.service_command(self.e.ev(text))

    def test_ctrl_on_pi(self):
        self.assertIn('下一轮生效', self.cmd('/model 主控 pi high'))
        self.say('你好')
        self.assertIn('PI-REPLY CTRL', self.said())
        a = self.calls('pi')[-1]['argv']
        self.assertEqual(a[a.index('--thinking') + 1], 'high'); self.assertNotIn('你好', ' '.join(a))
        self.assertIn('你好', self.calls('pi')[-1]['prompt'])
        self.assertIn('-e', a); self.assertIn('--no-approve', a)
        sid = a[a.index('--session-id') + 1]
        self.say('再说一句')
        a2 = self.calls('pi')[-1]['argv']
        self.assertEqual(a2[a2.index('--session-id') + 1], sid, '续接同一个会话')

    def test_ctrl_on_devin_resumes(self):
        self.assertIn('下一轮生效', self.cmd('/model 主控 devin'))
        self.say('你好')
        self.assertIn('DEVIN-REPLY CTRL', self.said())
        self.say('再说一句')
        out = self.said()
        self.assertIn('DEVIN-REPLY CTRL', out); self.assertNotIn('OLD-HISTORY', out, '重放的历史不当回复')
        self.assertEqual([c['method'] for c in self.calls('devin')], ['session/new', 'session/load'])
        self.assertFalse(self.calls('devin')[0]['imports']['claude'])
        logs = list(self.e.inst.rglob('*.devin-stderr.log'))
        self.assertEqual(len(logs), 1, '主控对话：Devin 的 stderr 单独存在钩子日志旁（*.devin-stderr.log）')
        self.assertIn('INFO', logs[0].read_text(), 'stderr 的内容在里面')
        self.assertNotIn('INFO', self.said(), 'Devin 的日志不进对话')

    def test_pm_on_devin_unhooked_step_stops(self):
        self.cmd('/model 主控 devin')
        os.environ['FCB_MODE'] = 'nohook'
        self.say('你好')
        out = self.said()
        self.assertNotIn('DEVIN-REPLY', out); self.assertIn('护栏钩子', out); self.assertIn('/model 主控 claude', out)


if __name__ == '__main__':
    unittest.main()
