"""private_guard 钩子的工作流编辑保护和 projects.json 失败关闭。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试；私密路径原来的用例在 test_scaffold.py
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class WorkflowGuardTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        self.t = self.e.t
        self.pj = self.e.inst / 'state' / 'projects.json'

    def hook(self, path, cwd=None, private='0'):
        env = self.e.clean_env(FCB_PRIVATE=private)
        ti = {'file_path': str(path), 'old_string': 'a', 'new_string': 'b'}
        inp = json.dumps({'tool_name': 'Edit', 'tool_input': ti, 'cwd': str(cwd or self.e.work)})
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'private_guard.py')], input=inp,
                              capture_output=True, text=True, env=env, cwd=str(cwd or self.e.work))

    def write_projects(self, value):
        d = self.t.members.pload(self.t._me())
        if value == 'missing-key': d['proj'].pop('workflow', None)
        else: d['proj']['workflow'] = value
        self.t.members.psave(self.t._me(), d)

    def test_legacy_relative_workflow_is_protected_independent_of_hook_cwd(self):
        wf = self.e.inst.parent / 'wfout'   # 实例外的 ../wfout：如果误按钩子 cwd 解释就会漏
        wf.mkdir(); (wf / 'SKILL.md').write_text('body', encoding='utf-8')
        deep = self.e.work / 'a' / 'b' / 'c'; deep.mkdir(parents=True)
        self.write_projects('../wfout')
        for cwd in (self.e.inst, deep):
            r = self.hook(wf / 'SKILL.md', cwd=cwd)
            self.assertEqual(r.returncode, 2, cwd)
            self.assertIn('工作流 skill', r.stderr)

    def test_projects_json_missing_is_a_new_instance_but_corrupt_or_unreadable_fails_closed(self):
        outside = self.e.work / 'x.txt'
        self.write_projects('../wfout')
        self.pj.unlink()
        self.assertEqual(self.hook(outside).returncode, 0)   # 文件不存在：新实例，没有项目工作流要保护

        self.pj.write_text('{bad json', encoding='utf-8')
        r = self.hook(outside)
        self.assertEqual(r.returncode, 2); self.assertIn('没法判断哪些文件是项目工作流', r.stderr)

        self.pj.write_text('[]', encoding='utf-8')
        r = self.hook(outside)
        self.assertEqual(r.returncode, 2); self.assertIn('最外层不是对象', r.stderr)

        self.pj.write_text('{}', encoding='utf-8')
        self.pj.chmod(0)
        self.addCleanup(lambda: os.chmod(self.pj, 0o600) if self.pj.exists() else None)
        r = self.hook(outside)
        self.assertEqual(r.returncode, 2); self.assertIn('读不了或已经损坏', r.stderr)

    def test_absolute_project_workflow_is_blocked_even_in_owner_dm(self):
        wf = self.e.work / 'wfabs'; wf.mkdir(); f = wf / 'SKILL.md'; f.write_text('body', encoding='utf-8')
        self.write_projects(str(wf))
        self.assertEqual((self.hook(f, private='0').returncode, self.hook(f, private='1').returncode), (2, 2))
        self.assertEqual(self.hook(self.e.work / 'other.txt').returncode, 0)

    def test_empty_search_roots_mean_no_full_text_search_rule(self):
        """search_roots 为空就是没配全库搜索：搜索命令不被改写，Grep 也不按全库搜索拦。"""
        cfgp = self.e.inst / 'config.json'
        cfg = json.loads(cfgp.read_text(encoding='utf-8'))
        cfg.setdefault('private', {})['search_roots'] = []
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = self.e.bash('private_guard.py', 'rg -l foo ~/notes', FCB_PRIVATE='0')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, '', '没配 search_roots 时不该改写搜索命令')
        r = self.e.hook('private_guard.py', 'Grep', {'pattern': 'x', 'path': str(self.e.home / 'notes')}, FCB_PRIVATE='0')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_internal_error_fails_closed_without_traceback(self):
        """private_guard 依赖 hook_failclosed：坏 JSON 是内部异常，exit 2、不吐 traceback，原因写异常类型和具体消息。"""
        r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'private_guard.py')], input='not json',
                           capture_output=True, text=True, env=self.e.clean_env())
        self.assertEqual(r.returncode, 2)
        self.assertNotIn('Traceback (most recent call last)', r.stderr)
        self.assertIn('没跑成', r.stderr)
        self.assertIn('JSONDecodeError', r.stderr); self.assertIn('Expecting value', r.stderr)

    def test_failclosed_exit_2_even_when_stderr_is_closed(self):
        """fd 2 已经写不进时也不能退回 1：护栏内部异常仍是失败关闭 exit 2。"""
        r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'private_guard.py')], input='not json',
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.e.clean_env(),
                           preexec_fn=lambda: os.close(2))
        self.assertEqual(r.returncode, 2)

    def test_failclosed_survives_exception_str_raising(self):
        """异常自己的 str() 再抛：写原因改用固定文字，退出码仍是 2。"""
        hook = Path(__file__).resolve().parents[1] / 'app' / 'hooks' / 'hook_failclosed.py'
        code = """import importlib.util, sys
p = sys.argv[1]
spec = importlib.util.spec_from_file_location('hfc', p)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.install()
class Bad(Exception):
    def __str__(self): raise RuntimeError('str also broken')
raise Bad('x')
"""
        r = subprocess.run([sys.executable, '-c', code, str(hook)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn('Traceback (most recent call last)', r.stderr)
        self.assertIn('没跑成', r.stderr)



if __name__ == '__main__':
    unittest.main()
