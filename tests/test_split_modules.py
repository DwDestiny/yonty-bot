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
import threading
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

B = set(dir(builtins)) | {'__file__', '__name__'}


def codes(co):
    yield co
    for c in co.co_consts:
        if isinstance(c, types.CodeType): yield from codes(c)


def deep_chains(co, head):
    """代码段里从 head 这几条指令连着取下去的名字（br.channels.lark_env）：至少两级才算，一级的由 SplitTest.check 管。"""
    ins = [(x.opname, x.argval) for x in dis.get_instructions(co) if x.opname not in ('EXTENDED_ARG', 'NOP', 'RESUME')]
    out = []
    for i, x in enumerate(ins):
        if x != head[0] or tuple(ins[i:i + len(head)]) != head: continue
        j, chain = i + len(head), []
        while j < len(ins) and ins[j][0].startswith(('LOAD_ATTR', 'LOAD_METHOD')):
            chain.append(ins[j][1]); j += 1
        if len(chain) >= 2: out.append(chain)
    return out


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
        for fg, bound in out.values():
            for name in fg['__all__']:
                if name in g and g[name] is fg.get(name): bound.append(name)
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
                fns = [v] if isinstance(v, types.FunctionType) else [m for m in vars(v).values() if isinstance(m, types.FunctionType)] if isinstance(v, type) else []
                for fn in fns:
                    while isinstance(fn, types.FunctionType) and isinstance(getattr(fn, '__wrapped__', None), types.FunctionType): fn = fn.__wrapped__   # contextmanager 包装壳是 stdlib 的 helper，要核的是任务代码本体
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
        old = ['tasks_box.py', 'tasks_cloud.py', 'tasks_diag.py', 'tasks_finish.py', 'tasks_quota.py', 'tasks_run.py', 'tasks_team.py']
        new = ['tasks_env.py', 'tasks_mcp.py', 'tasks_stream.py', 'tasks_lifecycle.py', 'tasks_tree_core.py', 'tasks_tree_needs.py', 'tasks_tree_ops.py',
               'tasks_index.py', 'tasks_cost.py', 'tasks_team_ops.py', 'tasks_sandbox.py', 'tasks_cli.py']
        self.check(self.t, 'tk', old + new)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for f in new:
            with open(os.path.join(root, 'app', f), encoding='utf-8') as fh: src = fh.read()
            self.assertLessEqual(len(src.splitlines()), 600, f)
            self.assertNotRegex(src, r'^(?:from\s+tasks\b|import\s+tasks\b)', f + ' 不许反向 import tasks')

    def test_wfpath_parts(self):
        self.check(self.t.wfpath, 'wf', ['wfpath_commit.py', 'wfpath_heredoc.py', 'wfpath_ind_scan.py', 'wfpath_ind_strip.py',
                                          'wfpath_ind_xargs.py', 'wfpath_inline.py', 'wfpath_tree.py', 'wfpath_writes.py'])

    def test_deep_cross_module_names_resolve_on_a_loaded_instance(self):
        """两级以上的跨模块引用在加载好的实例上逐级真的取得到：br.channels.lark_env、tk.members.aliases_of、渠道里的 self.host.tasks.tr。
        check 只核一级、按原模块的字典核：渠道包漏导出一个名字时，源码里的调用串写得没错，接收线程一起来才 AttributeError
        （真的起 loop 看的测试在 tests.test_channels.LarkReceiveLoopsTest；这里把全仓的多级引用一次核完）。
        运行时才有的名字核到那一级就停：值是 None（br.FT，开了飞书任务才有）、线程局部变量（br.TL）。"""
        b, t, bad, seen, pkg = self.b, self.t, [], set(), self.b.channels.__name__ + '.'
        one = lambda op, name: ((op, name),)   # 一条指令当起点
        on_bridge = [(one('LOAD_GLOBAL', 'br'), 'br.', b), (one('LOAD_GLOBAL', 'tasks'), 'tasks.', t), (one('LOAD_FAST', 'tasks'), 'tasks.', t)]
        on_tasks = [(one('LOAD_GLOBAL', 'tk'), 'tk.', t)]
        w = self.t.wfpath
        on_wf = [(one('LOAD_GLOBAL', 'wf'), 'wf.', w)]
        groups = [(pg, on_bridge) for pg, _ in self.parts(b, 'br')] + [(vars(b), on_bridge)] + [(pg, on_tasks) for pg, _ in self.parts(t, 'tk')] + [(vars(t), on_tasks)]
        groups += [(pg, on_wf) for pg, _ in self.parts(w, 'wf')] + [(vars(w), on_wf)]
        host_head = (('LOAD_FAST', 'self'), ('LOAD_ATTR', 'host'))
        groups += [(vars(m), [(host_head, 'self.host.', b)]) for n, m in list(sys.modules.items()) if n.startswith(pkg)]
        local = threading.local
        for g, heads in groups:
            fns = [(k, v) for k, v in g.items() if isinstance(v, types.FunctionType) and v.__globals__ is g]
            for k, v in g.items():
                if isinstance(v, type): fns += [(k + '.' + a, f) for a, f in vars(v).items() if isinstance(f, types.FunctionType) and f.__globals__ is g]
            for k, fn in fns:
                for co in codes(fn.__code__):
                    qname = getattr(co, 'co_qualname', co.co_name)
                    for head, dot, owner in heads:
                        for chain in deep_chains(co, head):
                            seen.add('.'.join(chain))
                            v = owner
                            for i, name in enumerate(chain):
                                try: v = getattr(v, name)
                                except AttributeError as e:
                                    bad.append(f'{os.path.basename(g.get("__file__") or "?")}:{k}:{qname} 用 {dot}{".".join(chain)}，运行时取不到（{e}）'); break
                                if v is None or isinstance(v, local): break
        self.assertEqual([], bad)
        self.assertGreater(len(seen), 300, '扫到的多级引用少得不对：扫描本身失效了（字节码变了？），这项测试就没在核')
        for chain in ('channels.lark_env', 'members.aliases_of'): self.assertIn(chain, seen, f'这次新加的跨模块名字 {chain} 没被核到')

    def test_patch_on_owner_reaches_parts(self):
        """测试和热替换改的是原模块的名字，拆出去的代码要看得到：例子是 /tasks（bridge_commands）用到的 task_line。"""
        self.e.task(title='甲')
        self.b.task_line = lambda t, who=False: 'PATCHED-LINE'
        self.assertIn('PATCHED-LINE', self.b.tasks_text(self.t.all_tasks()))
        w = self.t.wfpath
        old_hit = w._rx_hit
        self.addCleanup(setattr, w, '_rx_hit', old_hit)
        w._rx_hit = lambda p, text: True
        self.assertEqual(w.private_hit('Bash', {'command': 'echo x'}, {'paths': ['nomatch']}, '', '/home/nobody'), ('path', ''))


if __name__ == '__main__':
    unittest.main()
