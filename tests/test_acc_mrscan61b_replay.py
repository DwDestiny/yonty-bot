"""验收回放（r1-dfa96099）：往公开仓库建合并请求前扫私人信息的回归用例。

Input:  临时实例（tasks.py 与平台适配器）、本地裸仓库当 origin、假 gh/git、真实 bwrap 沙箱；名字和 ID 全是编的
Output: unittest 结果（在当前实现上应为红：下面是验收时复现出的问题）
Pos:    tests/ 下的验收回放测试，只按用户能碰到的入口写：沙箱里的 tasks.py mr、成员跑 tasks.py mr、服务收尾 agent_publish
"""
import json, os, shutil, subprocess, sys, threading, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_acc_p2_platforms_c2 as C2  # noqa: E402
import test_platforms as TP  # noqa: E402

OWNER, COLLEAGUE, GROUP = '沈六七', '尹二九', '土星排期群'
FEISHU = 'ou' + '_8f2c1b4d6e90a7c1'
PRIVATE_LOG = '/home' + '/ubuntu/work/notes/build.log'
CLEAN = '构建失败：见 #12，请主人看一下。\n\n```\nmake test\n```\n\n日志在 <家目录>/notes/build.log。'
GH_URL = 'https://github.com/a/b/pull/77'


class NonSandboxReplay(TP.TasksCase):
    """成员在沙箱外跑 tasks.py mr（tasks_finish.create_mr）时正文长度的两条路。"""

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': OWNER})
        self.visibility('a/b', 'PUBLIC')
        st = self.inst / 'state'; st.mkdir(exist_ok=True)
        (st / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')

    def test_body_file_near_github_limit_is_created(self):
        """GitHub 上限以内的大正文（--body-file 读进来的中文日志）要照常建成，不能因为要传给 gh 就抛 OSError。"""
        body = '中文日志行\n' * 10900   # 6.5 万字、174KB：在 GitHub 正文上限（65536 字符）以内，但超过一个命令行参数能放的 128KB
        f = self.root / 'big-body.md'; f.write_text(body, encoding='utf-8')
        argv = ['--title', '大正文', '--body-file', str(f), '--repo', str(self.repo), '--branch', 'bot/x-1']
        try:
            out = self.t.create_mr(argv)
        except OSError as e:
            self.fail('大段中文正文创建时报了 OSError：%s' % e)
        self.assertEqual(out, TP.GH_URL if hasattr(TP, 'GH_URL') else 'https://github.com/a/b/pull/12')


class AgentPublishReplay(TP.TasksCase):
    """服务替成员收尾自动建（tasks.agent_publish）：分支名命中时照拦，但回执不能把命中的分支名原话带出去。"""

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': OWNER})
        self.visibility('a/b', 'PUBLIC')
        st = self.inst / 'state'; st.mkdir(exist_ok=True)
        (st / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')

    def test_agent_publish_branch_refusal_receipt_does_not_echo_the_branch_name(self):
        branch = 'bot/x-' + GROUP
        self.git_in('checkout', '-q', '-b', branch)
        (self.repo / 'c').write_text('c\n', encoding='utf-8')
        self.git_in('add', 'c'); self.git_in('commit', '-qm', 'c'); self.git_in('push', '-q', 'origin', branch)
        out = self.t.agent_publish({'repo': str(self.repo), 'branch': branch, 'title': '标题'}, CLEAN)
        self.assertIn('源分支名里有群名', out)
        self.assertNotIn(GROUP, out, '拒建回执把命中的原分支名带出去了')


class SandboxReplay(unittest.TestCase):
    """真实 bwrap 沙箱里的 tasks.py mr。"""

    def setUp(self): self.h = C2.Harness(self)

    def _prep(self, vis):
        inst = self.h.inst
        cfgp = inst / 'config.json'
        cfg = json.loads(cfgp.read_text(encoding='utf-8')); cfg['owner_name'] = OWNER
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        st = inst / 'state'; st.mkdir(exist_ok=True)
        (st / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')
        (st / 'gh-visibility.json').write_text(json.dumps({'a/b': {'visibility': vis, 'at': time.time()}}), encoding='utf-8')

    def _run(self, repo, title, body, serve, timeout=8):
        inst = self.h.inst
        sc = self.h.work / 'scope-replay.json'; sc.write_text(json.dumps({'read': []}), encoding='utf-8')
        (inst / 'state' / 'tasks' / '1').mkdir(parents=True, exist_ok=True)
        task = {'id': 1, 'scope': str(sc), 'worktree': str(repo), 'repo': str(repo), 'branch': 'bot/x',
                'title': title, 'status': 'running', 'turn': 1, 'requester': {'owner': True}, 'origin': {'key': 'x'}}
        (inst / 'state' / 'tasks' / '1' / 'task.json').write_text(json.dumps(task, ensure_ascii=False), encoding='utf-8')
        tasks = self.h.load_tasks()
        box = tasks.sandbox(task)
        self.assertTrue(box, '沙箱要搭得起来：' + tasks.box_why(task))
        cmd = box + [sys.executable, str(inst / 'tasks.py'), 'mr', '--title', title, '--body', body,
                     '--repo', str(repo), '--branch', 'bot/x', '--target', 'main']
        stop = threading.Event(); requests = []
        if serve:
            def srv():
                while not stop.wait(0.05):
                    try:
                        p = inst / 'state' / 'tasks' / '1' / 'outbox.jsonl'
                        rows = [x for x in p.read_text(encoding='utf-8').splitlines() if x.strip()]
                        if len(rows) > len(requests): requests[:] = rows
                    except OSError: pass
                    tasks.outbox_drain(1)
            th = threading.Thread(target=srv, daemon=True); th.start()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=self.h.env(), timeout=timeout)
        finally:
            if serve: stop.set(); th.join(5)
        return r, requests

    def test_sandbox_private_repo_does_not_wait_for_the_service(self):
        """私有仓库在沙箱里照旧一次建成，不扫、不换、也不等服务（不该往发件箱写 mr_scan）。"""
        repo = self.h.make_repo('replay-priv', 'https://github.com/a/b.git')
        self._prep('private')
        r, reqs = self._run(repo, '标题', '正文 ' + COLLEAGUE, serve=True, timeout=8)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(reqs, [], '私有仓库在沙箱里发了扫描请求、等了服务：' + repr(reqs)[:200])

    def test_sandbox_clean_big_body_is_not_dropped_by_the_outbox(self):
        """沙箱里 GitHub 上限以内的大段干净正文要一次建成；发件箱一行 64KB 上限不能把整条扫描请求丢掉、让箱里白等 30 秒。"""
        repo = self.h.make_repo('replay-big', 'https://github.com/a/b.git')
        self._prep('PUBLIC')
        body = 'clean log line\n' * 4300   # 6.45 万字符，转成 JSON 一行超过 64KB
        try:
            r, _reqs = self._run(repo, '大正文', body, serve=True, timeout=6)
        except subprocess.TimeoutExpired:
            self.fail('沙箱里干净的大正文等了 6 秒还没办完（扫描请求被发件箱的超长行规则丢了）')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
