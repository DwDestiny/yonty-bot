"""主控换成 agy（3.31）、Pi 和 Devin（3.33）：服务给每个会话建工作区写钩子和守则，提示走标准输入，续接用 --conversation，
每一步都要经过护栏钩子，没经过就停、告诉主人怎么换回；旁听留在 Claude。

Input:  test_team 的临时实例；一个假的 agy（按官方无头模式的 stream-json 出事件，记下命令行和标准输入）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
    cl = "python3 " + os.path.join(os.path.dirname(os.environ["FCB_CONFIG"]), "tasks.py") + " handoff --project proj"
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
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy gemini-x high'))
        self.assertEqual(self.b.chat_tier(), [])           # 旁听还是 Claude，不带 agy 的模型名

    def test_switch_refused_when_not_configured(self):
        self.t.T['agents'].pop('agy')
        out = self.cmd('/model 主控 agy')
        self.assertIn('没装', out); self.assertIn('先不换', out)   # 自动发现后：没配等于 PATH 里找，找不到就是没装
        self.assertEqual(self.t.runtime('ctrl')['agent'], '')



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
