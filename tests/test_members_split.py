"""members 拆出的 10 个部件守约定：门面按 __all__ 绑回，部件只经 mb. 现取原模块名字，测试替换门面名字能穿透。

Input:  test_accept_flow.Inst 生成的临时实例（加载好的 bridge、tasks 和 members）
Output: unittest 结果
Pos:    tests/ 下按功能放的拆分测试。复用 test_split_modules 的 SplitTest.check / parts / deep_chains，
        不继承也不直接导入 SplitTest，避免 scripts/ci/split_tests.py matrix 把用例算重。
"""
import importlib.util
import os
import sys
import types
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_split_modules as _tsm  # noqa: E402

PARTS = (
    "members_names_store.py", "members_names_lookup.py", "members_projects.py", "members_perms.py",
    "members_widen.py", "members_add.py", "members_set.py", "members_profile.py", "members_mailbox.py",
    "members_cli.py",
)


class MembersSplitTest(unittest.TestCase):
    def setUp(self):
        self.e = _tsm.Inst(self)   # 只借它建好的实例目录；Inst 自己的 bridge 打过补丁，这里另外加载一份干净的
        sp = importlib.util.spec_from_file_location('split_' + uuid.uuid4().hex[:8], self.e.inst / 'members.py')
        self.m = importlib.util.module_from_spec(sp); sp.loader.exec_module(self.m)

    def test_members_parts(self):
        """10 个部件都绑回门面，__all__ 对得上、LOAD_GLOBAL 不绕过 mb.；mb. 的跨部件多级引用在加载好的实例上逐级取得到。"""
        probe = _tsm.SplitTest('test_bridge_parts')
        probe.check(self.m, 'mb', sorted(PARTS))
        parts = probe.parts(self.m, 'mb')
        self.assertEqual(len(parts), len(PARTS))
        groups = [pg for pg, _ in parts] + [vars(self.m)]
        bad, seen = [], set()
        head = ((('LOAD_GLOBAL', 'mb')),)
        local = __import__('threading').local
        for g in groups:
            fns = [(k, v) for k, v in g.items() if isinstance(v, types.FunctionType) and v.__globals__ is g]
            for k, v in g.items():
                if isinstance(v, type): fns += [(k + '.' + a, f) for a, f in vars(v).items() if isinstance(f, types.FunctionType) and f.__globals__ is g]
            for k, fn in fns:
                for co in _tsm.codes(fn.__code__):
                    qname = getattr(co, 'co_qualname', co.co_name)
                    for chain in _tsm.deep_chains(co, head):
                        seen.add('.'.join(chain))
                        v = self.m
                        for name in chain:
                            try: v = getattr(v, name)
                            except AttributeError as e:
                                bad.append(f'{os.path.basename(g.get("__file__") or "?")}:{k}:{qname} 用 mb.{".".join(chain)}，运行时取不到（{e}）'); break
                            if v is None or isinstance(v, local): break
        self.assertEqual([], bad)
        self.assertGreater(len(seen), 5, '扫到的 mb. 多级引用少得不对：扫描本身失效了')
        for chain in ('wfpath.projects_error', 'i18n.canon'):
            self.assertIn(chain, seen, f'跨部件名字 {chain} 没被核到')

    def test_patch_on_owner_reaches_parts(self):
        """测试和热替换改的是门面成员：部件里的查询看得到替换后的 load（跨 store 与 lookup 两个部件）。"""
        old = self.m.load
        self.addCleanup(setattr, self.m, 'load', old)
        self.m.load = lambda tk: {"members": {"X": {"name": "X", "display": "PATCHED", "status": "active"}},
                                  "approvals": [], "seq": 0}
        self.assertEqual(self.m.name_of(object(), "X"), "PATCHED")
        self.assertIsNone(self.m.get(object(), "Y"))


if __name__ == '__main__':
    unittest.main()
