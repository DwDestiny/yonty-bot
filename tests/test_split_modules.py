"""拆出去的模块（#86）守约定：只放代码，用到原模块的名字都经 br./tk. 现取，原模块按 __all__ 绑回。

Input:  test_accept_flow.Inst 生成的临时实例（加载好的 bridge、tasks）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试。新加的拆分文件、新加的函数都由这里兜着：漏了前缀、漏进 __all__、引用了原模块没有的名字都会挂
"""
import builtins
import dis
import importlib.util
import os
import uuid
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

B = set(dir(builtins)) | {'__file__', '__name__'}


def codes(co):
    yield co
    for c in co.co_consts:
        if isinstance(c, types.CodeType): yield from codes(c)


class SplitTest(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self)   # 只借它建好的实例目录；Inst 自己的 bridge 打过补丁，这里另外加载一份干净的
        sp = importlib.util.spec_from_file_location('split_' + uuid.uuid4().hex[:8], self.e.inst / 'bridge.py')
        self.b = importlib.util.module_from_spec(sp); sp.loader.exec_module(self.b); self.t = self.b.tasks

    def parts(self, owner, alias):
        """原模块里绑回来的函数和类，按它们所在的拆分模块分组。"""
        g, out = vars(owner), {}
        for v in g.values():
            fg = getattr(v, '__globals__', None)
            if fg is not None and fg is not g and alias in fg and '__all__' in fg: out[fg['__name__']] = (fg, [])
        for name, v in g.items():
            m = v.__globals__['__name__'] if isinstance(v, types.FunctionType) else v.__module__ if isinstance(v, type) else None
            if m in out: out[m][1].append(name)
        return list(out.values())

    def check(self, owner, alias, files):
        g = vars(owner)
        parts = self.parts(owner, alias)
        self.assertEqual(sorted(os.path.basename(p[0]['__file__']) for p in parts), sorted(files))
        for pg, bound in parts:
            f = os.path.basename(pg['__file__'])
            self.assertIs(pg[alias]._g, g, f)
            self.assertEqual(sorted(bound), sorted(pg['__all__']), f'{f} 的 __all__ 和绑回原模块的对不上')
            for name in pg['__all__']:
                v = pg[name]
                self.assertIs(g[name], v, f'{f}.{name} 没绑回原模块')
                fns = [v] if isinstance(v, types.FunctionType) else [m for m in vars(v).values() if isinstance(m, types.FunctionType)]
                for fn in fns:
                    for co in codes(fn.__code__):
                        qname = getattr(co, 'co_qualname', co.co_name)   # Python 3.10 没有 co_qualname，报错定位退回函数名
                        ins = list(dis.get_instructions(co))
                        for i, x in enumerate(ins):
                            if x.opname not in ('LOAD_GLOBAL', 'STORE_GLOBAL', 'DELETE_GLOBAL'): continue
                            self.assertEqual(x.opname, 'LOAD_GLOBAL', f'{f}:{qname} 直接改全局名字 {x.argval}（应写 {alias}.{x.argval} = …）')
                            if x.argval == alias:
                                j = i + 1
                                while ins[j].opname in ('COPY', 'DUP_TOP', 'EXTENDED_ARG'): j += 1   # COPY/DUP_TOP、EXTENDED_ARG 只是栈复制或宽度前缀（名字序号过 128 时出现），不带名字
                                if ins[j].opname not in ('LOAD_ATTR', 'LOAD_METHOD'): continue   # 3.10 的 br.x += 1 先 DUP_TOP；这里只核直接的属性读取
                                self.assertIn(ins[j].argval, g, f'{f}:{qname} 用 {alias}.{ins[j].argval}，原模块没有')
                            else:
                                ok = x.argval in B or (x.argval in pg and x.argval not in pg['__all__'] and x.argval != alias)
                                self.assertTrue(ok, f'{f}:{qname} 直接用了 {x.argval}：原模块的名字（含本文件里的函数）要写 {alias}.{x.argval}，测试替换原模块的名字才管用')

    def test_bridge_parts(self):
        self.check(self.b, 'br', ['bridge_ambient.py', 'bridge_channels.py', 'bridge_commands.py', 'bridge_keep.py', 'bridge_marks.py', 'bridge_menu.py', 'bridge_perms.py', 'bridge_relay.py',
                                    'bridge_routing.py', 'bridge_turns.py', 'bridge_watch.py'])

    def test_tasks_parts(self):
        self.check(self.t, 'tk', ['tasks_box.py', 'tasks_cloud.py', 'tasks_finish.py', 'tasks_quota.py', 'tasks_run.py', 'tasks_team.py'])

    def test_patch_on_owner_reaches_parts(self):
        """测试和热替换改的是原模块的名字，拆出去的代码要看得到：例子是 /tasks（bridge_commands）用到的 task_line。"""
        self.e.task(title='甲')
        self.b.task_line = lambda t, who=False: 'PATCHED-LINE'
        self.assertIn('PATCHED-LINE', self.b.tasks_text(self.t.all_tasks()))


if __name__ == '__main__':
    unittest.main()
