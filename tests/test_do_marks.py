"""办事的命令交进这一轮的收件格，回复原样发（3.21 起）：记录拼在回复后面交给管线，回复不会被吞掉。3.27 起老写法（写进回复的标记、tasks.py do 交的块）一律不执行。

Input:  test_team 的临时实例（Claude、systemd、lark-cli 都是假的），team.strict 打开
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。起因是 2026-11-28 那一轮：[转交] 把后面给主人的话当成备注带走了
"""
import json, os, subprocess, sys, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_team as TT
import legacy_marks

DO = {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': "python3 tasks.py do <<'EOF'\n[转交] proj\nEOF"}}]}}


class DoTest(TT.Base):
    def turns(self, ctrl, pm=()):
        """ctrl、pm：依次要回的 (回复, [交的块，照老写法写，翻成命令记录交进收件格])，用完回 [不回]。"""
        c, p = list(ctrl), list(pm)
        def respond(prompt, env, cmd):
            q = p if env.get('FCB_LAYER') == 'pm' else c
            text, blocks = q.pop(0) if q else ('[不回]', [])
            box = self.b.BOXES.get(env.get('FCB_BOX'))
            self.assertIsNotNone(box, '每一轮都有收件格')
            for x in blocks: box['blocks'].extend(legacy_marks.translate(x, env.get('FCB_LAYER') == 'pm', self.b)[1])
            return text
        self.e.respond = respond

    def handed(self):
        return [p for p in self.pm_prompts() if '[主控转交]' in p]

    def test_reply_is_not_swallowed_by_handover(self):
        """2026-11-28 那一轮：先交 [转交]，回复写给主人的话。话原样发出，备注里没有它。"""
        self.turns([('好，就用模拟的账号。验收过了我再跟你说。', ['[转交] proj\n主人定了用模拟账号代替第二个账号'])])
        self.say('用模拟的账号吧')
        self.assertIn('好，就用模拟的账号。验收过了我再跟你说。', self.said())
        h = self.handed()
        self.assertEqual(len(h), 1)
        self.assertIn('用模拟账号代替第二个账号', h[0]); self.assertNotIn('验收过了我再跟你说', h[0])

    def test_failed_block_comes_back_as_receipt(self):
        """项目名写错：回复先不发，退回让它用命令重新交；改对了才发，说“已转”就是真转了。"""
        self.turns([('好，转了', ['[转交] Proj\n做']), ('好，转了', ['[转交] proj\n做'])])
        self.say('交给 proj')
        got = [s['prompt'] for s in self.e.streams if '[服务回执]' in s['prompt']]
        self.assertEqual(len(got), 1); self.assertIn('没有项目 Proj', got[0]); self.assertIn('用命令重新交', got[0])
        self.assertEqual(len(self.handed()), 1); self.assertIn('好，转了', self.said())

    def test_old_style_marks_in_reply_are_sent_back_once(self):
        """老会话照旧把标记写进回复：退回一次改用命令。"""
        self.e.old_style = True
        self.turns([('[转交] proj\n做\n\n好的', []), ('好的，转了', ['[转交] proj\n做'])])
        self.say('交给 proj')
        self.assertTrue(any('3.27 起写在回复里的标记一律不执行' in s['prompt'] for s in self.e.streams))
        self.assertEqual(len(self.handed()), 1); self.assertIn('好的，转了', self.said()); self.assertNotIn('[转交]', self.said())

    def test_old_style_twice_is_not_run_and_person_is_told(self):
        """退回以后还写在回复里：不执行（3.27），标记和块不给人看，回复末尾写明没办，不让人以为转了。"""
        self.e.old_style = True
        self.turns([('好的\n[转交] proj\n做 OLD-9', []), ('好的，转了\n[转交] proj\n做 OLD-9', [])])
        self.say('交给 proj')
        self.assertEqual(self.handed(), [])
        said = self.said()
        self.assertIn('这些没办', said); self.assertNotIn('OLD-9', said); self.assertNotIn('[转交] proj', said.split('（')[0])
    def test_silent_reply_with_blocks(self):
        """回复是 [不回]：块照样执行，什么都不发。"""
        self.turns([('[不回]', ['[转交] proj\n做'])])
        n = len([s for s in self.e.sent if s[0] == 'reply'])
        self.say('交给 proj')
        self.assertEqual(len(self.handed()), 1)
        self.assertEqual(len([s for s in self.e.sent if s[0] == 'reply']), n)

    def test_old_turn_marks_file_reloads_without_running(self):
        """3.24–3.26 落盘的收件格（tasks.py do 交的文字块）：新代码重跑同一轮时不执行，这一轮开头告诉会话改用命令重交；改交了照办。"""
        f = Path(self.b._box_file('om_rerun')); f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({'key': 'p2p:oc_p', 'blocks': ['[转交] proj\n做 OLD-RERUN'], 'quiet': False}, ensure_ascii=False))
        seen = []
        def respond(p, env, cmd):
            seen.append(p)
            box = self.b.BOXES.get(env.get('FCB_BOX'))
            box['blocks'].append({'op': 'handoff', 'project': 'proj', 'text': '做 NEW-RERUN'})
            return '好，转了'
        self.e.respond = respond
        s = self.b.get_session('p2p:oc_p')
        out = self.b.run_claude('p2p:oc_p', s, 'x', True, True, 'oc_p', quiet=True, idem='om_rerun')
        self.assertIn('上次用 tasks.py do 交的这些块没执行', seen[0]); self.assertIn('OLD-RERUN', seen[0])
        self.assertNotIn('OLD-RERUN', out); self.assertIn('NEW-RERUN', out); self.assertFalse(f.exists())
        self.assertEqual(self.b.team.rec_of(out.split('\n')[-1])['op'], 'handoff')


    def test_pm_not_mine_with_words_goes_back(self):
        """项目经理退回 [不是我的] 时后面还写了一句：照旧按开头认，主控重新判断，那句话不发给人。"""
        self.turns([('好，交给 proj 了', ['[转交] proj\n做']), ('这个我自己答：不用交。', [])],
                   [('[不是我的]\n这不是 proj 的事', [])])
        self.say('交给 proj')
        self.assertNotIn('这不是 proj 的事', self.said()); self.assertIn('这个我自己答', self.said())


SCRIPT = '''import json, subprocess, sys
prompt = sys.stdin.read()
open(sys.argv[1], "a").write(json.dumps(prompt) + "\\n")
say = lambda o: print(json.dumps(o), flush=True)
if "[主控转交]" in prompt:
    say({"type": "result", "subtype": "success", "result": "[不回]", "session_id": "s-pm", "usage": {}}); sys.exit()
if "--max-turns" in sys.argv and sys.argv[sys.argv.index("--max-turns") + 1] == "4":
    say({"type": "result", "subtype": "success", "result": "接着交代完了。", "session_id": "s-e2e", "usage": {}}); sys.exit()
say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "cd x && python3 tasks.py handoff --project proj <<'EOF'"}}]}})
r = subprocess.run([sys.executable, sys.argv[2], "handoff", "--project", "proj"], input="做 E2E-7", capture_output=True, text=True)
say({"type": "user", "message": {"content": [{"type": "tool_result", "content": r.stdout + r.stderr}]}})
if sys.argv[3] == "max":
    say({"type": "result", "subtype": "error_max_turns", "is_error": True, "session_id": "s-e2e"})
else:
    say({"type": "result", "subtype": "success", "result": "好，交给 proj 了。", "session_id": "s-e2e", "usage": {}})
'''


class RealStreamTest(TT.Base):
    """真的读流、真的登记、子进程真的跑 tasks.py handoff 走套接字：一条主人私聊从收到消息到转交、回复。"""

    def go(self, mode):
        srv = self.b.ident_start(); self.addCleanup(srv.close)
        sc, log = Path(self.e.base) / 'fake_claude.py', Path(self.e.base) / f'prompts-{mode}.jsonl'
        sc.write_text(SCRIPT)
        o = (self.b.stream_claude, self.b.base_cmd, self.b.prime)
        self.b.stream_claude = self.e.real_stream
        self.b.base_cmd = lambda stream=False, layer=None: [sys.executable, str(sc), str(log), str(self.e.inst / 'tasks.py'), mode]
        self.b.prime = lambda sid, layer=None: subprocess.CompletedProcess([], 0, '', '')
        try: self.say('交给 proj 去做')
        finally: self.b.stream_claude, self.b.base_cmd, self.b.prime = o
        return [json.loads(l) for l in log.read_text().splitlines()]

    def test_owner_turn_end_to_end(self):
        ps = self.go('ok')
        self.assertTrue(any('[主控转交]' in p and '做 E2E-7' in p for p in ps), '项目经理收到了交来的块')
        self.assertIn('好，交给 proj 了。', self.said()); self.assertNotIn('[转交]', self.said())

    def test_blocks_kept_across_max_turns_handoff(self):
        ps = self.go('max')   # 第一次读流撞了步数上限，第二次（--max-turns 4）收尾：先交的块不丢
        self.assertTrue(any('[主控转交]' in p and '做 E2E-7' in p for p in ps))
        self.assertIn('接着交代完了。', self.said())


class OldDoTest(TT.Base):
    """tasks.py do（3.21–3.26 交标记块的写法）3.27 起不收：回执写清每种块换成哪条命令，收件格里什么都没进。"""

    def test_do_refused_over_socket_with_the_command_to_use(self):
        srv = self.b.ident_start(); self.addCleanup(srv.close)
        tok = self.b.box_open('p2p:oc_p', None)
        self.b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': tok}); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.box_expect(tok, DO)
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'do'], input='[转交] proj\n做\n[服务命令] diag',
                           capture_output=True, text=True, env=self.e.clean_env(), timeout=60)
        self.assertNotIn('收下了', r.stdout)
        for w in ('不收了', '[转交] 用 handoff', '[服务命令] 用 diag'): self.assertIn(w, r.stdout + r.stderr)
        self.assertEqual(self.b.BOXES[tok]['blocks'], [])


if __name__ == '__main__':
    unittest.main()
