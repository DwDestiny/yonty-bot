"""验收回放（slim2）：五条规矩改成代码拦之后，ctl 够不着的两条走真实用户路径各走一次“该拦的”和“不该拦的”。

Input: test_accept_flow.Inst 的临时实例；主控的假 Claude 换成会真发工具调用的脚本，读流换回真的（ctl 的夹具把读流整个换成了假的，
       主控聊天轮进不了限时那一段）；时限只经实例配置 chat_command_timeout_min 改，不改代码里的常量
Output: unittest 结果；_tmp/evidence/ 存在时写 replay-slim2.json（主人收到的原话、负责人拿到的回执）
Pos:    tests/ 下的验收回放，只按约定写、只走用户碰得到的入口（dispatch 发话、[转交]/[派活] 块、任务交回），不联网，不跑真的 Claude。

对接口的假设（约定没写死、这里按常理定的）：
1. “停这一轮”看结果：主人收到带“转交后台任务”的提示，跑命令的那个模型进程不再活着。
2. “回执教怎么写”是给办事的智能体看的回执：原样记进证据，只断言里面点了毛病（照抄、太长）。
3. 配置里的时限写 0.05 分钟（3 秒）只为跑得快；提示里“超过 N 分钟”按整分钟向上取整，不看 N 的具体数。
"""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

EVIDENCE = os.path.join(A.ROOT, '_tmp', 'evidence', 'replay-slim2.json')
HEAD = '#!/usr/bin/env python3\nimport json, os, sys, time\nsys.stdin.read()\nstate = os.environ["FAKE_STATE"]\nos.makedirs(state, exist_ok=True)\n'


def said(e):
    return [x[2] for x in e.sent if x[0] == 'reply']


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return not open(f'/proc/{pid}/stat', encoding='utf-8').read().rsplit(')', 1)[1].strip().startswith('Z')
    except (OSError, IndexError):
        return False


class Slim2Guards(unittest.TestCase):
    def evidence(self, name, **rows):
        if not os.path.isdir(os.path.dirname(EVIDENCE)): return
        p = EVIDENCE
        data = {}
        if os.path.exists(p):
            with open(p, encoding='utf-8') as f: data = json.load(f)
        data[name] = rows
        with open(p, 'w', encoding='utf-8') as f: json.dump(data, f, ensure_ascii=False, indent=2)

    # ---- 主控聊天轮里单条 shell 命令超时 ----
    def chat_turn(self, timeout_min, tool_call, ends):
        def patch(c):
            c['chat_command_timeout_min'] = timeout_min
            c['chat_keepalive_min'] = 0   # 假模型读到标准输入末尾才开工，常驻进程等不到它的第一行输出；常驻进程下的限时留给真实例
        e = A.Inst(self, cfg_patch=patch)
        events = (   # 先记下进程号，再吐 init 和一次 shell 调用
            'open(os.path.join(state, "chat.pid"), "w").write(str(os.getpid()))\n'
            'p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)\n'
            'p({"type": "system", "subtype": "init"})\n'
            'p({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_use", "id": "sh1", "name": "Bash", "input": {"command": "%s"}}]}})\n' % tool_call)
        tail = ('time.sleep(0.5)\n'
               'p({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": "sh1"}]}})\n'
               'p({"type": "result", "result": "做完了", "is_error": False, "total_cost_usd": 0.1})\n') if ends else 'time.sleep(30)\n'
        script = HEAD + events + tail
        (e.bin / 'claude').write_text(script, encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        e.b.stream_claude = e.real_stream   # ctl 的夹具换成了假的读流；这里换回真的，聊天轮才真的起模型进程、读它的事件
        t0 = time.time()
        e.b.dispatch(e.ev('等一下'))
        e.drain()
        with open(os.path.join(str(e.fake_state), 'chat.pid'), encoding='utf-8') as f: pid = int(f.read())
        time.sleep(1.5)
        return e, said(e), time.time() - t0, alive(pid)

    def test_slow_chat_command_stops_turn_and_says_handoff(self):
        e, replies, secs, running = self.chat_turn(0.05, 'sleep 30', ends=False)
        self.evidence('slow-command-timeout-3s', replies=replies, seconds=round(secs, 1), model_process_alive=running)
        self.assertTrue(any('转交后台任务' in x for x in replies), replies)
        self.assertLess(secs, 25, '没等到聊天轮总超时就把这一轮停了')
        self.assertFalse(running, '跑长命令的模型进程还活着')

    def test_short_chat_command_with_default_limit_is_untouched(self):
        e, replies, secs, running = self.chat_turn(5, 'echo hi', ends=True)
        self.evidence('short-command-default-5min', replies=replies, seconds=round(secs, 1), model_process_alive=running)
        self.assertTrue(replies, '短命令这一轮要照常回话')
        self.assertFalse(any('转交后台任务' in x for x in replies), replies)
        self.assertLess(secs, 20, '短命令不该等满时限')

    # ---- 转交、派活的标题：照抄原话、太长 ----
    def lead_dispatch(self, words, title):
        e = A.Inst(self)
        e.respond = lambda prompt, env, cmd: '[转交] proj 做'
        e.lead_script = [f'[派活]\n仓库: {e.repo}\n标题: {title}\n角色: 开发\n验证: true\n任务书:\n把这件事做完。\n[/派活]']
        e.b.dispatch(e.ev(words))
        e.drain()
        if e.lead_script:   # 同 ctl：负责人这一轮没起来就先叫醒，再把它排好的话当它这一轮交的办掉
            e.wake_lead(); e.drain()
        made = [x for x in e.t.all_tasks() if x.get('title') == title and not x.get('chat')]
        return e, made

    TITLES = (('copied', '请把登录页的扫码登录补上，顺手补测试', '照抄'), ('near-copy', '把登录页的扫码登录补上，顺手补测试', '照抄'),
              ('too-long', '做' * 41, '太长'))

    def title_receipts(self):
        words = '请把登录页的扫码登录补上，顺手补测试'
        out = {}
        for name, title, _hint in self.TITLES:
            e, made = self.lead_dispatch(words, title)
            out[name] = {'tasks_created': len(made), 'receipts': list((e.last_lead or ('', []))[1]), 'task_created': bool(made)}
        e, made = self.lead_dispatch(words, '补扫码登录')
        out['short-overlap'] = {'tasks_created': len(made), 'receipts': list((e.last_lead or ('', []))[1]), 'task_created': bool(made)}
        self.evidence('title-refusals', owner_words=words, **out)
        return out

    def test_copied_and_overlong_titles_are_refused_and_short_one_passes(self):
        out = self.title_receipts()
        for name, _title, _hint in self.TITLES:
            self.assertFalse(out[name]['task_created'], f'{name} 的标题不该建出任务：{out[name]}')
        self.assertTrue(out['short-overlap']['task_created'], '短标题、只跟原话重合几个字的要照常建任务')

    @unittest.expectedFailure   # 记下现在的样子：负责人派活时被拒，拿到的回执只有“出错了（ValueError）”，没执教怎么写；修好了这条会变成“意外通过”
    def test_refusal_receipt_tells_how_to_write(self):
        out = self.title_receipts()
        for name, _title, hint in self.TITLES:
            self.assertTrue(hint in json.dumps(out[name]['receipts'], ensure_ascii=False), (name, out[name]['receipts']))

if __name__ == '__main__':
    unittest.main()
