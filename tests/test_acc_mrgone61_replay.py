"""验收回放（mrgone61）：合并请求按编号取代码时，取不到要说清是哪个合并请求和下一步；members.md 里讲护栏重定向的那句要和钩子一致。

Input:  test_fetchrepo.FetchAlwaysBase 的临时实例；本地 bare 仓库顶替 github.com / codeup.aliyun.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放测试，按任务书约定写、不看实现：合并请求编号不存在/平台查不到源目标分支时，
        回执要有链接和下一步，不能把服务的 SystemExit 漏成“服务没回话”；members.md 写的 `done < ~/.ssh/id_rsa` 要真被钩子拦下。
"""
import json
import os
import subprocess
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchMrMissingReplayTest(FetchAlwaysBase):
    def test_nonexistent_github_merge_request_names_link_and_next_step(self):
        """GitHub 合并请求编号不存在（gh pr view 查不到源/目标分支）：回执要有链接、说明哪条查不到、下一步怎么办。"""
        self.make_remote('github.com/acme/lib.git')
        task = self.e.task(owner=False)
        url = 'https://github.com/acme/lib/pull/9999'
        obj = self.tk.platforms.get('github')
        with mock.patch.object(obj, 'mr_refs', side_effect=ValueError('GitHub merge-request lookup failed')):
            out = self.task_fetch(task, url)
        msg = str(out.get('err') or out.get('ok') or '')
        self.assertIn(url, msg, msg)
        self.assertIn('下一步', msg, msg)

    def test_codeup_api_failure_is_a_plain_error_not_service_silence(self):
        """云效接口 404/无权限（平台 api 抛 SystemExit）：成员要收到人话，不是服务没回话或异常漏出来。"""
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        url = 'https://codeup.aliyun.com/org/ns/lib/change/9999'
        out = self.task_fetch(task, url)
        self.assertIn('p1', str(out.get('ok') or ''), out)
        obj = self.tk.platforms.get('codeup')
        with mock.patch.object(obj, 'api', side_effect=SystemExit('platform.codeup.api_error')):
            try:
                self.e.b.perm_decide('p1', 'once')
            except SystemExit as e:
                self.fail(f'云效接口报错漏成 SystemExit，服务没回话：{e}')
        inbox = '\n'.join(x.get('text', '') or '' for x in self.t.inbox_items(task['id']))
        msg = inbox or str(self.task_fetch(task, url))
        self.assertIn(url, msg, msg)
        self.assertIn('下一步', msg, msg)

    def test_members_md_redirect_example_is_blocked_by_hook(self):
        """members.md：从凭据目录的文件重定向输入（done < ~/.ssh/id_rsa）也拦。拿实例里真钩子跑一遍。"""
        task = self.e.task(owner=False)
        if not os.path.isdir(task.get('worktree') or ''):
            self.t.make_worktree(task)
        hook = os.path.join(str(self.e.inst), 'hooks', 'scope_guard.py')
        # 主幕僚裁定：单独半句 done < 文件 在 shell 里是语法错误、读不到东西，文档改写成完整的循环，这里跟着验完整命令
        payload = {'tool_name': 'Bash', 'tool_input': {'command': 'while read l; do echo "$l"; done < ~/.ssh/id_rsa'}, 'cwd': task['worktree']}
        r = subprocess.run([sys.executable, hook], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.e.clean_env(), cwd=task['worktree'])
        self.assertEqual(r.returncode, 2, r.stderr or r.stdout)
