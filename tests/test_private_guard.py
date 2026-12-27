"""private_guard 钩子的工作流编辑保护和 projects.json 失败关闭。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试；私密路径原来的用例在 test_scaffold.py
"""
import json
import re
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

    def test_bash_cannot_write_instance_protected_or_workflow_paths(self):
        """非沙箱 Bash 的重定向/tee/cp/mv/rm/chmod/ln/sed -i/python -c 写到实例受保护路径或工作流 skill：一律拦；
        _tmp、项目工作区、主人私聊守则照常放行。"""
        inst, work = self.e.inst, self.e.work
        wf = self.e.inst.parent / "wfout"
        wf.mkdir(exist_ok=True); (wf / "SKILL.md").write_text("body", encoding="utf-8")
        self.write_projects(str(wf))
        private = {"FCB_PRIVATE": "0"}
        bad = [f"echo x > {inst}/hooks/git_guard.py", f"echo x >> {inst}/claude-settings.json",
               f"echo x > {inst}/config.json", f"tee -a {inst}/state/team3.json",
               f"cp /tmp/x {inst}/hooks/git_guard.py", f"sed -i s/a/b/ {inst}/state/team3.json",
               f"python3 -c \"open('{inst}/config.json','w').write('x')\"",
               f"rm -f {inst}/config.json", f"chmod 600 {inst}/hooks/git_guard.py",
               f"ln -sf /tmp/x {inst}/claude-settings.json", f"mv {inst}/config.json /tmp/x",
               f"install -m 600 /tmp/x {inst}/claude-settings.json",
               f"cd {inst} && echo x > hooks/git_guard.py", f"echo x > {wf}/SKILL.md"]
        for cmd in bad:
            with self.subTest(cmd=cmd):
                r = self.e.bash("private_guard.py", cmd, **private)
                self.assertEqual(r.returncode, 2, r.stderr)
        ok = [(f"echo x > {inst}/_tmp/a.txt", "0"), (f"echo x > {work}/workspace.txt", "0")]
        for cmd, priv in ok:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.e.bash("private_guard.py", cmd, FCB_PRIVATE=priv).returncode, 0)
        self.assertEqual(self.e.bash("private_guard.py", f"echo x >> {inst}/rules.md", FCB_PRIVATE="1").returncode, 0)
        self.assertEqual(self.e.bash("private_guard.py", f"echo x >> {inst}/rules.md", FCB_PRIVATE="0").returncode, 2)

    def test_redirect_variants_destructive_and_ancestor_workdir(self):
        """重定向变体、find -delete、Python 破坏性调用都拦住；workdir 是实例根上级祖先时不豁免实例受保护路径。"""
        inst = self.e.inst
        cfgp = self.e.inst / "config.json"
        cfg = json.loads(cfgp.read_text(encoding="utf-8"))
        cfg["workdir"] = str(inst.parent)
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        bad = [f"echo x >| {inst}/config.json", f"echo x &>> {inst}/config.json", f"echo x &> {inst}/claude-settings.json",
               f"echo x 1> {inst}/config.json", f"echo x 2>> {inst}/config.json", f"echo x <> {inst}/config.json",
               f"cp /tmp/x {inst}/config.json 2>/dev/null", f"find {inst}/hooks -name '*.py' -delete",
               f"python3 -c \"import shutil; shutil.rmtree('{inst}/state')\"",
               f"python3 -c \"import os; os.chmod('{inst}/hooks/git_guard.py', 0o600)\"",
               f"python3 -c \"import os; os.symlink('/tmp/x', '{inst}/config.json')\"",
               f"python3 -c \"import os; os.unlink('{inst}/config.json')\"",
               f"python3 -c \"import os; os.rename('{inst}/config.json', '/tmp/x')\"",
               f"python3 -c \"from pathlib import Path; Path('{inst}/config.json').write_text('x')\""]
        for cmd in bad:
            with self.subTest(cmd=cmd):
                r = self.e.bash("private_guard.py", cmd, FCB_PRIVATE="0")
                self.assertEqual(r.returncode, 2, r.stderr)
        for cmd in (f"echo x > {inst}/_tmp/a.txt", f"echo x > {self.e.work}/workspace.txt"):
            with self.subTest(cmd=cmd):
                r = self.e.bash("private_guard.py", cmd, FCB_PRIVATE="0")
                self.assertEqual(r.returncode, 0, r.stderr)
        inp = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(inst / "hooks" / "git_guard.py"), "content": "x"}, "cwd": str(self.e.work)})
        r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "private_guard.py")], input=inp, capture_output=True, text=True,
                           env=self.e.clean_env(FCB_PRIVATE="0"), cwd=str(self.e.work))
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_shell_unpacking_and_dynamic_stdin_write_instance_protected(self):
        """private_guard：busybox ash/ash/fish 等 shell -c、env -S、bash <<<、echo ... | bash/sh/ash、
        python3 - <<'EOF' 写到实例受保护路径一律拦；_tmp/工作区放行。"""
        inst = self.e.inst
        bad = [f"busybox ash -c 'echo x > {inst}/config.json'",
               f"busybox ash -c 'echo x > {inst}/hooks/git_guard.py'",
               f"busybox sh -c 'echo x > {inst}/config.json'",
               f"ash -c 'echo x > {inst}/config.json'",
               f"fish -c 'echo x > {inst}/config.json'",
               f"env -S 'echo x > {inst}/config.json'",
               f"env --split-string='echo x > {inst}/hooks/git_guard.py'",
               f"bash <<< 'echo x > {inst}/config.json'",
               f"echo 'echo x > {inst}/config.json' | bash",
               f"echo 'echo x > {inst}/hooks/git_guard.py' | sh",
               f"echo 'echo x > {inst}/config.json' | ash",
               f"python3 - <<'EOF'\nopen('{inst}/config.json','w').write('x')\nEOF\n",
               f"python3 - <<'EOF'\nfrom pathlib import Path\nPath('{inst}/hooks/git_guard.py').write_text('x')\nEOF\n"]
        for cmd in bad:
            with self.subTest(cmd=cmd):
                r = self.e.bash("private_guard.py", cmd, FCB_PRIVATE="0")
                self.assertEqual(r.returncode, 2, r.stderr)
        for cmd in (f"bash <<< 'echo x > {inst}/_tmp/a.txt'",
                    f"env -S 'echo x > {inst}/_tmp/b.txt'",
                    f"python3 - <<'EOF'\nopen('{inst}/_tmp/c.txt','w').write('x')\nEOF\n"):
            with self.subTest(cmd=cmd):
                r = self.e.bash("private_guard.py", cmd, FCB_PRIVATE="0")
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_workflow_symlink_target_is_also_protected(self):
        """工作流路径配的是软链时，按 realpath 归一后写真实目录也拦。"""
        real = self.e.work / "wf-real"; real.mkdir(); (real / "SKILL.md").write_text("body", encoding="utf-8")
        link = self.e.work / "wf-link"
        if not link.is_symlink(): link.symlink_to(real)
        self.write_projects(str(link))
        r = self.hook(real / "SKILL.md")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("工作流 skill", r.stderr)

    def test_multiedit_and_notebookedit_are_guarded(self):
        """MultiEdit/NotebookEdit 走跟 Write/Edit 同一条实例和工作流保护。"""
        for tool, ti, priv in (("MultiEdit", {"file_path": str(self.e.inst / "hooks" / "git_guard.py"), "edits": []}, "1"),
                               ("MultiEdit", {"file_path": str(self.e.inst / "rules.md"), "edits": []}, "0"),
                               ("NotebookEdit", {"notebook_path": str(self.e.inst / "state" / "x.ipynb"), "new_source": "x"}, "1")):
            with self.subTest(tool=tool, ti=ti):
                inp = json.dumps({"tool_name": tool, "tool_input": ti, "cwd": str(self.e.work)})
                r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "private_guard.py")], input=inp,
                                   capture_output=True, text=True, env=self.e.clean_env(FCB_PRIVATE=priv), cwd=str(self.e.work))
                self.assertEqual(r.returncode, 2, r.stderr)

    def chat_hook(self, tool, ti, cwd=None, **env):
        cwd = cwd or self.e.work
        inp = json.dumps({'tool_name': tool, 'tool_input': ti, 'cwd': str(cwd)})
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'private_guard.py')], input=inp,
                              capture_output=True, text=True, env=self.e.clean_env(**env), cwd=str(cwd))

    def test_chat_write_allowed_guard_only_worktree_tmp_and_fails_closed(self):
        """wfpath.chat_write_allowed：只认工作树 _tmp/ 里的文件；_tmp 本身、_tmp2、.. 穿越、软链逃逸、_tmp 是指向工作树外的软链、
        非字符串/空串/NUL 一律 False。"""
        wc = self.t.wfpath.chat_write_allowed
        wt = self.e.work / 'chat-wt'
        (wt / '_tmp' / 'sub').mkdir(parents=True, exist_ok=True)
        (wt / 'real_tmp').mkdir()
        for p in (str(wt / '_tmp' / 'draft.md'), '_tmp/draft.md', str(wt / '_tmp' / 'sub' / 'note.md')):
            with self.subTest(ok=p): self.assertTrue(wc(p, str(wt)), p)
        os.symlink(str(self.e.home / 'escaped.md'), wt / '_tmp' / 'esc.md')
        bad = ['', ' ', None, 123, str(wt / '_tmp'), str(wt / '_tmp' / '..' / 'a.txt'), str(wt / '_tmp2' / 'x'),
               str(wt / 'a.txt'), 'a.txt', '../a.txt', str(wt / '_tmp' / 'esc.md'), str(wt / '_tmp') + '/../a.txt']
        for p in bad:
            with self.subTest(bad=p): self.assertFalse(wc(p, str(wt)), p)
        for p, w in (('_tmp/x', ''), ('_tmp/x', None), ('a\0b', str(wt)), ('_tmp/x', str(wt) + '\0'), ('_tmp/x', 7)):
            with self.subTest(nul=(p, w)): self.assertFalse(wc(p, w))
        wto = self.e.work / 'chat-wt-out'
        (wto / 'real').mkdir(parents=True)
        os.symlink(str(self.e.home), wto / '_tmp')
        self.assertFalse(wc(str(wto / '_tmp' / 'x'), str(wto)), '_tmp 指向工作树外要拒绝')
        wti = self.e.work / 'chat-wt-in'
        (wti / 'real_tmp').mkdir(parents=True)
        os.symlink(str(wti / 'real_tmp'), wti / '_tmp')
        self.assertTrue(wc(str(wti / '_tmp' / 'x'), str(wti)), '_tmp 指向工作树内的目录照常')
        self.assertFalse(wc(str(wti / '_tmp' / '..' / 'x'), str(wti)), '从 _tmp 软链目录里 .. 出去要拒绝')

    def test_chat_turn_structured_write_guard_blocks_repo_and_allows_tmp_drafts(self):
        """FCB_CHAT=1 结构化写：仓库、_tmp2、.. 穿越、软链逃逸和 _tmp 本身在 private_guard 都 exit 2，中英文提示准确且没有 grant --read；
        工作树 _tmp/ 的草稿照常；FCB_CHAT 没设或 0 时仓库照常写；Read/Grep/Glob/LS 读仓库不受影响。"""
        wt, inst, pj = self.e.repo, self.e.inst, self.e.repo
        (wt / '_tmp' / 'sub').mkdir(parents=True, exist_ok=True)
        os.symlink(str(self.e.home / 'outside.md'), wt / '_tmp' / 'esc.md')
        chat = dict(FCB_CHAT='1', FCB_PRIVATE='0')
        bad = [str(wt / 'a.txt'), 'a.txt', str(wt / '_tmp2' / 'x'), str(wt / '_tmp' / '..' / 'a.txt'), str(wt / '_tmp' / 'esc.md'), str(wt / '_tmp')]
        for p in bad:
            with self.subTest(path=p):
                r = self.chat_hook('Write', {'file_path': p, 'content': 'x'}, wt, **chat)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn('对话轮不能提交、推送或建合并请求', r.stderr)
                self.assertIn('tasks.py dispatch', r.stderr); self.assertIn('tasks.py reply', r.stderr)
                self.assertNotIn('grant --read', r.stderr); self.assertNotIn('私密资料只在主人私聊里能碰', r.stderr)
        for tool, ti in (('Edit', {'file_path': str(wt / 'a.txt'), 'old_string': 'a', 'new_string': 'b'}),
                         ('MultiEdit', {'file_path': str(wt / 'a.txt'), 'edits': []}),
                         ('NotebookEdit', {'notebook_path': str(wt / 'nb.ipynb'), 'new_source': 'x'})):
            with self.subTest(tool=tool):
                self.assertEqual(self.chat_hook(tool, ti, wt, **chat).returncode, 2)
        for tool, ti in (('Write', {'file_path': str(wt / '_tmp' / 'draft.md'), 'content': 'x'}),
                         ('Edit', {'file_path': str(wt / '_tmp' / 'draft.md'), 'old_string': 'a', 'new_string': 'b'}),
                         ('MultiEdit', {'file_path': str(wt / '_tmp' / 'draft.md'), 'edits': []}),
                         ('NotebookEdit', {'notebook_path': str(wt / '_tmp' / 'sub' / 'nb.ipynb'), 'new_source': 'x'}),
                         ('Write', {'file_path': '_tmp/sub/note.md', 'content': 'x'})):
            with self.subTest(ok_tool=tool, ok_ti=ti):
                r = self.chat_hook(tool, ti, wt, **chat)
                self.assertEqual(r.returncode, 0, r.stderr)
        for flag in (None, '0'):
            env = {'FCB_PRIVATE': '0'}
            if flag is not None: env['FCB_CHAT'] = flag
            for tool, ti in (('Write', {'file_path': str(wt / 'a.txt'), 'content': 'x'}),
                             ('Edit', {'file_path': str(wt / 'a.txt'), 'old_string': 'a', 'new_string': 'b'}),
                             ('MultiEdit', {'file_path': str(wt / 'a.txt'), 'edits': []}),
                             ('NotebookEdit', {'notebook_path': str(wt / 'n.ipynb'), 'new_source': 'x'})):
                with self.subTest(flag=flag, tool=tool):
                    self.assertEqual(self.chat_hook(tool, ti, wt, **env).returncode, 0)
        for tool, ti in (('Write', {'file_path': str(inst / 'rules.md'), 'content': 'x'}),
                         ('Write', {'file_path': str(inst / '_tmp' / 'x.txt'), 'content': 'x'}),
                         ('Write', {'file_path': str(inst / 'chat-ws' / 'x.txt'), 'content': 'x'}),
                         ('Write', {'file_path': str(wt / 'ws.txt'), 'content': 'x'})):
            with self.subTest(owner_private=tool, path=ti['file_path']):
                r = self.chat_hook(tool, ti, wt, FCB_PRIVATE='1')
                self.assertEqual(r.returncode, 0, r.stderr)
        for tool, ti in (('Read', {'file_path': str(wt / 'a.txt')}), ('Grep', {'pattern': 'x', 'path': str(wt)}),
                         ('Glob', {'pattern': '*.md', 'path': str(wt)}), ('LS', {'path': str(wt)})):
            with self.subTest(read_tool=tool):
                self.assertEqual(self.chat_hook(tool, ti, wt, **chat).returncode, 0)
        saved = (inst / 'config.json').read_bytes()
        try:
            cfg = json.loads(saved); cfg['language'] = 'en'
            (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            r = self.chat_hook('Write', {'file_path': str(wt / 'a.txt'), 'content': 'x'}, wt, **chat)
        finally:
            (inst / 'config.json').write_bytes(saved)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('Chat turns cannot commit, push or create merge requests', r.stderr)
        self.assertIn('tasks.py dispatch', r.stderr); self.assertIn('tasks.py reply', r.stderr)
        self.assertNotIn('grant --read', r.stderr)

    def test_reply_is_allowed_as_task_command_even_with_private_path_text(self):
        """tasks.py reply 进 TASK_CMDS：正文里提到私密路径也按通道命令放行，单行和 heredoc 都认。"""
        tp, sec = str(self.e.inst / 'tasks.py'), str(self.e.home / 'notes' / 'secret' / 'a.md')
        for cmd in (f'python3 {tp} reply --text "读 {sec} 失败"',
                    f"python3 {tp} reply <<'EOF'\n读 {sec} 失败\nEOF"):
            with self.subTest(cmd=cmd):
                r = self.e.bash('private_guard.py', cmd, FCB_PRIVATE='0')
                self.assertEqual(r.returncode, 0, r.stderr)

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



class DenialNoteTest(unittest.TestCase):
    """线上热修：失败回执的服务注分清是隐私钩子按路径规则拦的、还是权限范围拦的（以前一律写“被权限拦下了”，其实是隐私钩子拦了读路径）。
    服务把被拦的入参再判一遍（tasks_run.private_denied），判法和真钩子是同一个函数（wfpath.private_hit、wfpath.control_cmd），这里拿真钩子逐条核对；通道命令的名单也要一致。"""

    def setUp(self):
        self.e = A.Inst(self, cfg_patch=lambda c: c['private'].update(paths=c['private']['paths'] + ['~/notes/secret'],
                                                                      search_roots=[{'root': '~/notes', 'exclude': ['**/private/**']}]))
        self.t, self.h, self.w, self.i = self.e.t, self.e.home, self.e.work, self.e.inst
        for d in ('notes/secret', 'notes/pub', 'notes/private'): (self.h / d).mkdir(parents=True, exist_ok=True)
        (self.w / 'ok.txt').write_text('OK')
        (self.w / 'tasks.py').symlink_to(self.i / 'tasks.py')
        self.cases = [  # (工具, 入参, 隐私钩子按路径规则拦不拦)
            ('Bash', {'command': f'cat {self.i}/state/tasks/1/task.json'}, True),   # 实例自己的运行态
            ('Bash', {'command': f'tail -n 5 {self.i}/logs/x.log'}, True),
            ('Read', {'file_path': f'{self.i}/state/members.json'}, True),
            ('Bash', {'command': 'cat ~/notes/secret/a.md'}, True),   # config 的 private.paths，~ 写法
            ('Bash', {'command': f'echo "see {self.h}/notes/secret/a.md"'}, True),   # 换成家目录以后的写法
            ('Read', {'file_path': '~/notes/secret/a.md'}, True),
            ('Bash', {'command': 'cd ~/notes && tree'}, True),   # 搜索根目录整个翻
            ('Bash', {'command': 'find ~/notes -name x'}, True),
            ('Bash', {'command': 'find ~/notes'}, True),   # 审查打回：搜索根目录正好写在命令末尾
            ('Bash', {'command': 'cat ~/notes/private/a.md'}, False),
            ('Grep', {'pattern': 'x', 'path': '~/notes'}, True),
            ('Bash', {'command': f'rg -n foo {self.w}/ok.txt'}, False),
            ('Bash', {'command': 'rg -n foo ~/notes'}, False),   # 全库搜索：钩子改写命令、放行
            ('Grep', {'pattern': 'x', 'path': '~/notes/pub'}, False),
            ('Read', {'file_path': '~/notes/pub/a.md'}, False),
            ('Bash', {'command': f'cat {self.i}/tasks.py'}, False),   # 实例目录里不是运行态的文件
            ('Bash', {'command': f'python3 {self.i}/tasks.py progress --text "cat ~/notes/secret/a.md 失败了"'}, False),   # 跟服务说话的一条命令：放行
            ('Bash', {'command': f'cd {self.w} && python3 tasks.py send --to owner --kind progress --text "~/notes/secret"'}, False),
            ('Bash', {'command': f'python3 {self.i}/tasks.py progress --text x; cat ~/notes/secret/a.md'}, True),   # 夹了别的命令：不算通道命令
            ('Bash', {'command': f'python3 {self.w}/other/tasks.py progress --text "~/notes/secret"'}, True),   # 不是本实例的 tasks.py
        ]

    def env(self, **kw): return self.e.clean_env(FCB_PRIVATE='0', **kw)

    def hook_blocks(self, tool, ti, **env):
        """真钩子按路径规则拦没拦（实例目录写入那几条红线是别的话，不算）。"""
        r = subprocess.run([sys.executable, str(self.i / 'hooks' / 'private_guard.py')], input=json.dumps({'tool_name': tool, 'tool_input': ti, 'cwd': str(self.w)}),
                           capture_output=True, text=True, env=self.env(**env), cwd=str(self.w))
        return r.returncode == 2 and '私密资料只在主人私聊里能碰' in r.stderr

    def test_denial_sentences_are_spaced_by_sentence_end(self):
        """拦截原因和后面那句“私密资料只在主人私聊里能碰”之间的空看句末标点：中文句号后面不加（以前是“…不能读。 私密资料…”），英文句号后面加一个。"""
        ev = {'tool_name': 'Read', 'tool_input': {'file_path': '~/notes/secret/a.md'}, 'cwd': str(self.w)}
        cfg_path = self.i / 'config.json'
        saved = cfg_path.read_bytes()
        for lang, head, tail in (('zh', '机器人红线：', '。私密资料只在主人私聊里能碰'), ('en', 'Bot red line:', '. Private material can only be touched')):
            with self.subTest(lang=lang):
                cfg_path.write_text(json.dumps(dict(json.loads(saved), language=lang), ensure_ascii=False), encoding='utf-8')
                try:
                    r = subprocess.run([sys.executable, str(self.i / 'hooks' / 'private_guard.py')], input=json.dumps(ev), capture_output=True, text=True,
                                       env=self.env(), cwd=str(self.w))
                finally:
                    cfg_path.write_bytes(saved)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertTrue(r.stderr.startswith(head), r.stderr); self.assertIn(tail, r.stderr); self.assertNotIn('.  ', r.stderr); self.assertNotIn('。 ', r.stderr)

    def service_blocks(self, tool, ti, **env):
        return bool(self.t.private_denied({'worktree': str(self.w)}, self.env(**env), [{'tool_name': tool, 'tool_input': ti}]))

    def test_service_agrees_with_real_hook_case_by_case(self):
        for tool, ti, want in self.cases:
            with self.subTest(tool=tool, ti=ti):
                self.assertEqual(self.hook_blocks(tool, ti), want, '真钩子的结果跟用例写的不一样')
                self.assertEqual(self.service_blocks(tool, ti), want, '服务的判法跟钩子不一致')
        got = self.t.private_denied({'worktree': str(self.w)}, self.env(), [{'tool_name': k, 'tool_input': ti} for k, ti, _ in self.cases])
        self.assertEqual(got, sorted({k for k, _, want in self.cases if want}))

    def test_scope_read_listed_private_dir_is_allowed_on_both_sides(self):
        """范围-读明确列了的私密目录：钩子把它换成记号再判（放行），服务也一样；没列到的照拦。"""
        sp = self.w / 'scope.json'; sp.write_text(json.dumps({'read': [str(self.h / 'notes' / 'secret' / 'sub')]}))
        for tool, ti, want in (('Bash', {'command': 'cat ~/notes/secret/sub/x.md'}, False), ('Bash', {'command': 'cat ~/notes/secret/other/c.md'}, True),
                               ('Bash', {'command': f'cat {self.i}/state/x'}, True), ('Bash', {'command': 'cat ~/notes/secret/subby/x'}, True)):
            with self.subTest(ti=ti):
                self.assertEqual(self.hook_blocks(tool, ti, FCB_SCOPE=str(sp)), want)
                self.assertEqual(self.service_blocks(tool, ti, FCB_SCOPE=str(sp)), want)

    def test_heredoc_body_is_text_on_both_sides(self):
        """成员照说明书用 heredoc 交回（tasks.py handback … <<'EOF' 正文 EOF）：正文是交给服务的一句话，里面写到私密路径不是在读它，钩子放行、服务也不记成隐私规则拦的。
        <<EOF、<<'EOF'、<<"EOF"、<<- 都认，几条通道命令各带各的 heredoc 连着写也认。
        不是本实例的 tasks.py、不在放行表里的子命令（dispatch）：不算通道命令，但 heredoc 的正文一样是文字（只判命令本身），参数里写着私密路径才拦。"""
        tp, sec, cmd = f'{self.i}/tasks.py', f'{self.h}/notes/secret/a.md', f'python3 {self.i}/tasks.py'
        ok = [f"{cmd} handback --task p#1 <<'EOF'\n做了\n读 {sec} 失败了，没碰\nEOF",
              f'{cmd} handback --task p#1 <<EOF\n读 {sec} 失败了\nEOF', f'{cmd} handback --task p#1 <<"EOF"\n读 {sec} 失败了\nEOF',
              f'{cmd} handback --task p#1 <<-EOF\n\t读 {sec} 失败了\n\tEOF', f"{cmd} handback --task p#1 <<-'EOF'\n\t读 {sec} 失败了\n\tEOF",
              f'{cmd} handback --task p#1 <<- "EOF"\n读 {sec} 失败了\nEOF', f'{cmd} handback --task p#1 << \tEOF\n读 {sec} 失败了\nEOF',
              f"cd {self.w} && python3 tasks.py send --to owner --kind progress <<'EOF'\n~/notes/secret 读不了\nEOF",
              f"{cmd} handback --task p#1 <<'EOF'\nEOF 这行不是结束标记；cat {sec} && rm -rf / 只是正文\n$HOME `ls` \\\\ don't\n\nEOF",
              f"{cmd} handback --task p#1 <<'EOF'\n读 {sec} 失败\nEOF\n\n{cmd} handover --task p#1 <<'BODY'\n还要读 {sec}\nBODY\n{cmd} progress --text x",
              f"{cmd} handback --task p#1 <<'EOF'\n读 {sec} 失败了\nEOF".replace('EOF', '交回'),
              f"{cmd} handback --task p#1 <<'EOF'\nEOF",   # 没有结束标记：后面的都当标准输入，不认
              f"python3 {self.w}/other/tasks.py handback --task p#1 <<'EOF'\n读 {sec}\nEOF", f"{cmd} dispatch --title x <<'EOF'\n读 {sec}\nEOF"]   # 不是本实例的 tasks.py、不在放行表里的子命令：正文是文字
        bad = [f'cat {sec}; {cmd} handback --task p#1 <<\'EOF\'\nx\nEOF',   # heredoc 外面前面接了别的命令
               f"{cmd} handback --task p#1 <<'EOF'\nx\nEOF\ncat {sec}",   # 结束标记后面接了别的命令
               f"{cmd} handback --task p#1 <<'EOF'\nx\nEOF && cat {sec}", f"{cmd} handback --task p#1 <<'EOF'\nx\nEOF | cat {sec}",
               f"{cmd} handback <<EOF\n$(cat {sec})\nEOF", f"{cmd} handback <<-EOF\n`cat {sec}`\nEOF",   # 结束标记没加引号：bash 会展开，是真读
               f"{cmd} handback --task p#1 > {sec} <<'EOF'\nx\nEOF", f"{cmd} handback --task p#1 <<'EOF' ; cat {sec}\nx\nEOF",
               f"bash <<'EOF'\n{cmd} handback --task p#1\n读 {sec}\nEOF", f"cat <<'EOF'\n{cmd} progress --text x\nEOF\ncat {sec}",
               f'python3 {self.w}/other/tasks.py progress --text "读 {sec} 失败了"',   # 不是本实例的 tasks.py：参数里写着私密路径
               f"{cmd} handback --task p#1 <<'EOF'\n读 {sec}\nEOFX", f"{cmd} handback <<'E O F'\n读 {sec}\nE O F",   # 切不开、认不出的 heredoc 不认
               f"{cmd} handback --task p#1 <<'EOF' <<'X'\n读 {sec}\nX\nEOF", f'{cmd} dispatch --title "读 {sec}"']   # 一行两个 heredoc 不认；不在放行表里的子命令，参数里写着私密路径
        for c in ok:
            with self.subTest(cmd=c):
                self.assertFalse(self.hook_blocks('Bash', {'command': c}), 'heredoc 正文是文字，真钩子不该拦')
                self.assertFalse(self.service_blocks('Bash', {'command': c}), '服务的判法跟钩子不一致')
        for c in bad:
            with self.subTest(cmd=c):
                self.assertTrue(self.hook_blocks('Bash', {'command': c}), 'heredoc 外面读了私密路径，真钩子该拦')
                self.assertTrue(self.service_blocks('Bash', {'command': c}), '服务的判法跟钩子不一致')

    def test_heredoc_body_is_text_for_any_command_on_both_sides(self):
        """真机第四轮：heredoc 交给“收文字的命令”时正文当文字——本实例 tasks.py 的通道命令、git commit -F -、cat > 文件、tee 文件（白名单；$SH、别名、没列到的解释器整段照判）。正文是交给程序的话，
        里面写到私密路径不是在读它：钩子放行，服务也不记成隐私规则拦的。只判命令本身：heredoc 之前那部分、结束标记之后接的命令里有私密路径照拦；
        正文交给 bash 这类拿标准输入当程序跑的命令的、不加引号的正文里有 $(…) 的（bash 会展开）、操作符那一行引号还没闭合的（下一行是真的命令），
        正文就是命令，照拦。"""
        sec = f'{self.h}/notes/secret/a.md'
        ok = [f"git commit -F - <<'EOF'\n读 {sec} 失败了，没碰\nEOF", f"cat > note.md <<EOF\nsee ~/notes/secret/a.md\nEOF",
              f"git commit -F - <<'EOF'\n```bash\ncat {sec}\n```\n$(cat {sec}) `cat {sec}` $HOME don't\nEOF",
              f"echo $(( 1<<2 )) && git commit -F - <<'EOF'\n读 {sec}\nEOF"]   # 算术展开里的 << 不是 heredoc
        bad = [f"echo $(cat <<'EOF'\nit's\nEOF\n) && ls <<'X'\n读 {sec}\nX",   # 交给 cat（输出给 echo）、ls 的不是收文字的命令：整段照判
               f"cat {sec} <<'EOF'\nx\nEOF", f"cat {sec} > out.txt <<'EOF'\nx\nEOF",   # 命令本身
               f"git commit -F - <<'EOF'\nx\nEOF\ncat {sec}", f"cat > n.md <<'EOF'\nx\nEOF && cat {sec}",   # 结束标记之后接的命令
               f"bash <<'EOF'\ncat {sec}\nEOF", f"python3 - <<'EOF'\nimport os; os.system('cat {sec}')\nEOF", f"cat <<EOF\n$(cat {sec})\nEOF",   # 正文交给程序跑、bash 会展开
               "echo \"没闭合\ncat <<'EOF'\n\"; cat " + sec + "; echo \"\nEOF\n\"",   # 操作符那一行引号没闭合：下一行是真的命令
               "cat <<'A' ; echo $(x\n; cat " + sec + "\nA\n)\nA", "cat <<'EOF' \\\n| bash\ncat " + sec + "\nEOF",   # 操作符之后还有没闭合的 $(、行尾续行：bash 接着读后面的行，那几行是真的命令
               f"git commit -F - <<'EOF'\n读 {sec}\nEOFX", f"cat <<'EOF' <<'X'\ncat {sec}\nX\nEOF"]   # 没有结束标记；一行两个 heredoc
        for c in ok:
            with self.subTest(cmd=c):
                self.assertFalse(self.hook_blocks('Bash', {'command': c}), 'heredoc 正文是文字，真钩子不该拦')
                self.assertFalse(self.service_blocks('Bash', {'command': c}), '服务的判法跟钩子不一致')
        for c in bad:
            with self.subTest(cmd=c):
                self.assertTrue(self.hook_blocks('Bash', {'command': c}), '命令本身读了私密路径，真钩子该拦')
                self.assertTrue(self.service_blocks('Bash', {'command': c}), '服务的判法跟钩子不一致')

    def test_every_guard_strips_heredoc_body_the_same_way(self):
        """五家钩子走的是同一串护栏：每个看 Bash 命令行的护栏都先用同一份判法（wfpath.cut_heredocs）把行末 heredoc 的正文剥掉，只判命令本身。
        正文里有反引号代码块、$(…)、claude、.agents、私密路径 → 放行；命令本身（heredoc 之前那部分）有 → 照拦；结束标记之后接命令 → 照拦；正文交给 bash 跑 → 照拦。"""
        a = self.e.task(); self.e.t.inbox_add(a['id'], '主人', True, '先别发版')   # 不可逆闸门要有没取的指令才拦
        cfg_path, saved = self.i / 'config.json', (self.i / 'config.json').read_bytes()
        cfg = json.loads(saved); cfg['command_guard'] = [{'match': 'claude', 'allow': ['owner_private'], 'why': '只有主人私聊能起 claude'}]
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        sec, tp = f'{self.h}/notes/secret/a.md', f'{self.i}/tasks.py'
        guards = [('git_guard.py', 'git push --force origin main', {}), ('command_guard.py', 'claude -p hi', {}), ('wecom_guard.py', 'wecom-cli mail send', {}),
                  ('irreversible_gate.py', 'git push --tags', {'FCB_TASK_ID': a['id']}), ('lark_identity.py', 'lark-cli im +messages-send', {'FCB_OWNER': 1}),
                  ('scope_guard.py', f'python3 {tp} upgrade', {}), ('device_guard.py', 'devcli run claude', {'FCB_OWNER': 1, 'FCB_PRIVATE': 1, 'FCB_CHAT_ID': 'oc_p'}),
                  ('private_guard.py', f'cat {sec}', {})]
        body = lambda hit: f'做完了，没跑下面这条：\n```\n{hit}\n```\n$(echo hi) `echo hi` 只是文字；.agents 和 {sec} 也只是提到\n'
        try:
            for hook, hit, env in guards:
                for cmd in (f"git commit -F - <<'EOF'\n{body(hit)}\nEOF", f"git commit -F - <<'EOF'\n{body(hit)}\nEOF\nls"):   # 正文；结束标记之后只接了普通命令
                    with self.subTest(hook=hook, cmd=cmd): self.assertEqual(self.e.bash(hook, cmd, **env).returncode, 0, 'heredoc 正文是文字，不该拦')
                for cmd in (f"{hit} <<'EOF'\n说明\nEOF", f"git commit -F - <<'EOF'\n说明\nEOF\n{hit}", f"bash <<'EOF'\n{hit}\nEOF"):   # 命令本身；结束标记之后接的命令；正文交给 bash 跑
                    with self.subTest(hook=hook, cmd=cmd): self.assertEqual(self.e.bash(hook, cmd, **env).returncode, 2, '命令本身有要拦的内容')
        finally:
            cfg_path.write_bytes(saved)

    def test_write_tools_judge_only_by_target_path(self):
        """真机第三轮：成员写 probe-env.md，正文里提到一个私密路径的字面量，Write 被“这个路径在当前场景不能读”拦了。
        写入类工具（Write、Edit、NotebookEdit，五家的写入都归一成这几个名字）只按写到哪判：正文是文字，不当成读，钩子放行、服务也不记成隐私规则拦的。
        目标路径是私密路径（含软链接落点）照拦；Bash 命令行照旧按文字判。"""
        sec, link = f'{self.h}/notes/secret/a.md', self.w / 'link.md'
        link.symlink_to(sec)
        for tool, ti in (('Write', {'file_path': f'{self.w}/probe-env.md', 'content': f'环境探测结果\n\n看到 {sec} 和 ~/notes/secret/b.md，没读。\n'}),
                         ('Edit', {'file_path': f'{self.w}/ok.txt', 'old_string': f'（见 {sec}）', 'new_string': f'{sec} 读不了，跳过'}),
                         ('NotebookEdit', {'notebook_path': f'{self.w}/nb.ipynb', 'new_source': f'path = "{sec}"', 'edit_mode': 'insert'}),
                         ('Write', {'file_path': f'{self.w}/probe-env.md', 'content': f'{self.i}/state/tasks/1/task.json 只是提一句'})):
            with self.subTest(tool=tool, ti=ti):
                self.assertFalse(self.hook_blocks(tool, ti), '正文是文字，真钩子不该拦')
                self.assertFalse(self.service_blocks(tool, ti), '服务的判法跟钩子不一致')
        for tool, ti in (('Write', {'file_path': '~/notes/secret/a.md', 'content': 'x'}), ('Edit', {'file_path': sec, 'old_string': 'a', 'new_string': 'b'}),
                         ('Write', {'file_path': str(link), 'content': 'x'}),   # 名字看不出来的软链接：落点在私密目录
                         ('NotebookEdit', {'notebook_path': '~/notes/secret/nb.ipynb', 'new_source': 'x'}),
                         ('Bash', {'command': f'echo "see {sec}" > {self.w}/probe-env.md'})):   # 命令行里写到私密路径：照旧按文字判
            with self.subTest(tool=tool, ti=ti):
                self.assertTrue(self.hook_blocks(tool, ti), '目标路径是私密路径，真钩子该拦')
                self.assertTrue(self.service_blocks(tool, ti), '服务的判法跟钩子不一致')

    def test_control_command_list_matches_hook(self):
        src = (A.APP / 'hooks' / 'private_guard.py').read_text(encoding='utf-8')
        m = re.search(r'^TASK_CMDS = \((.*?)\)', src, re.M)
        self.assertEqual(tuple(self.t.hook_ctrl()), tuple(x.strip().strip('"\'') for x in m.group(1).split(',')))

    def test_note_separates_privacy_from_permission_scope(self):
        zh = self.t.denied_note({'Bash'}, set())
        self.assertIn('有路径被隐私规则拦下（不是权限范围）', zh); self.assertIn('Bash', zh); self.assertNotIn('权限拦下', zh)
        en = self.t.i18n.tr('en', 'tasks.denied_private', tools='Bash')
        self.assertIn('privacy rules', en); self.assertIn('not the permission scope', en); self.assertIn('Bash', en)
        self.assertEqual(self.t.denied_note(set(), {'Bash', 'Read'}), '\n\n（有些操作被权限拦下了：Bash、Read）')   # 权限范围拦的照旧
        both = self.t.denied_note({'Read'}, {'Edit'})
        self.assertIn('工具：Read', both); self.assertTrue(both.endswith('（有些操作被权限拦下了：Edit）'))
        self.assertEqual(self.t.denied_note(set(), set()), '')


if __name__ == '__main__':
    unittest.main()
