"""智能体登记表可扩展：往登记表加一个假的智能体 demo，派活（dispatch --agent）和成员（member --agent）的参数校验都跟着认；
报错里列出的可选名字也跟着登记表走；没登记时 demo 照旧被拒。

Input:  test_ops_cmds.Harness 的临时实例；测试里给实例的 agents.py 临时追加一个假智能体 demo，用完还原；命令走真的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，内容全是虚构的
"""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC

ORIGINAL = ('claude', 'zcode', 'agy', 'pi', 'devin')
DEMO = '''

class Demo(Claude):
    name = "demo"
    label = "Demo"


AGENTS["demo"] = Demo
ALIAS["demo"] = "demo"
'''


class Registry(OC.Harness):
    def register_demo(self):
        """只改这个临时实例里的 agents.py：追加一个 demo，测试结束还原。"""
        p = self.e.inst / 'agents.py'
        old = p.read_text(encoding='utf-8')
        self.addCleanup(lambda: p.write_text(old, encoding='utf-8'))
        p.write_text(old + DEMO, encoding='utf-8')

    def say_cmd(self, args):
        r = self.run_cmd(args, '做\n已核实: 读过\n边界: 无\n验收: true\n交回: 输出')
        return r.stdout + r.stderr

    @staticmethod
    def rejected(out):
        """调用方看到的“名字不被接受”：回执报参数不对，或写明只能是哪几个、哪个选项无效。"""
        return any(w in out for w in ('参数不对', '只能是', 'invalid choice'))

    def dispatch(self, agent):
        return self.say_cmd(['dispatch', '--title', '甲', '--repo', str(self.e.repo), '--role', '开发', '--verify', 'true', '--agent', agent])

    def member(self, agent):
        return self.say_cmd(['member', '--do', 'set', '--name', 'Nobody', '--agent', agent])

    def test_dispatch_accepts_registered_demo(self):
        """验收 1：登记了 demo，dispatch --agent demo 的参数校验放行。"""
        self.register_demo()
        out = self.dispatch('demo')
        self.assertFalse(self.rejected(out), out)

    def test_member_accepts_registered_demo(self):
        """验收 1：登记了 demo，member --agent demo 的参数校验放行（后面可能因别的原因办不成，但不是名字不对）。"""
        self.register_demo()
        out = self.member('demo')
        self.assertFalse(self.rejected(out), out)

    def test_member_bad_agent_lists_demo_and_originals(self):
        """验收 2：登记了 demo 后，给成员写个不存在的智能体，报错列出 demo 和原有每一家。"""
        self.register_demo()
        out = self.member('nosuchagent')
        for n in ORIGINAL + ('demo',): self.assertIn(n, out, f'可选名字里缺 {n}：{out}')

    def test_dispatch_bad_agent_lists_demo_and_originals(self):
        """验收 2 的派活一侧：不存在的名字被拒，列出的可选名字含 demo 和原有每一家。"""
        self.register_demo()
        out = self.dispatch('nosuchagent')
        for n in ORIGINAL + ('demo',): self.assertIn(n, out, f'可选名字里缺 {n}：{out}')

    def test_dispatch_rejects_demo_when_not_registered(self):
        """验收 3：没登记 demo，dispatch --agent demo 被拒。"""
        out = self.dispatch('demo')
        self.assertTrue(self.rejected(out), out)

    def test_member_rejects_demo_when_not_registered(self):
        """验收 3：没登记 demo，member --agent demo 也被拒。"""
        out = self.member('demo')
        self.assertTrue(self.rejected(out), out)

    def test_bad_agent_without_demo_lists_originals_only(self):
        """对照：没登记时，报错只列原有的每一家，不含 demo。"""
        out = self.member('nosuchagent')
        for n in ORIGINAL: self.assertIn(n, out, out)
        self.assertNotIn('demo', out, out)


if __name__ == '__main__':
    unittest.main()
