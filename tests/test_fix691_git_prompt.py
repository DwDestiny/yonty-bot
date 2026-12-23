"""回归测试：GIT_ENV_PIN 补齐 GIT_TERMINAL_PROMPT=0，防止 PTY 下 git 死等凭据提问（#691）。

Input: app/tasks_mcp.py 的 GIT_ENV_PIN / hook_env
Output: unittest 结果
Pos: 新增回归测试
"""
import fcntl
import http.server
import json
import os
import pty
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import copy_code_dirs, repo_files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'app'
OWNER = 'ou_' + '0' * 32
BOT = 'ou_' + '1' * 32


class Fix691GitPromptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.inst = base / 'inst'
        cls.work = base / 'work'
        cls.inst.mkdir()
        cls.work.mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT,
                   workdir=str(cls.work),
                   tasks={'enabled': True, 'root': str(base / 'tasks'), 'max_running': 1,
                          'approval_hours': 24, 'heartbeat_min': 30, 'identity_fallback': True})
        cfg['channels']['wecom'].update(enabled=True, owner_userid='boss')
        cfg['ambient']['enabled'] = False
        (cls.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        for f in (p for p in repo_files('app') if p.parent == TEMPLATES and p.suffix == '.py'):
            (cls.inst / f.name).write_text(f.read_text(encoding='utf-8'), encoding='utf-8')
        copy_code_dirs(cls.inst)
        (cls.inst / 'roles').mkdir(exist_ok=True)
        shutil.copytree(TEMPLATES / 'roles', cls.inst / 'roles', dirs_exist_ok=True)
        gh = cls.inst / 'hooks' / 'git'
        gh.mkdir(parents=True, exist_ok=True)
        shutil.copy(TEMPLATES / 'hooks' / 'git' / 'fcb-githook', gh / 'fcb-githook')
        os.chmod(gh / 'fcb-githook', 0o755)
        link = gh / 'pre-push'
        if not link.exists():
            os.symlink('fcb-githook', link)
        import importlib.util
        spec = importlib.util.spec_from_file_location('fcb_fix691', cls.inst / 'bridge.py')
        b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        cls.b = b
        cls.t = b.tasks

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_git_env_pin_disables_terminal_prompt_in_real_pty(self):
        t = self.t
        self.assertEqual(t.GIT_ENV_PIN['GIT_TERMINAL_PROMPT'], '0')
        for owner in (True, False):
            for private in (True, False):
                env = t.hook_env(owner, private, 'x')
                self.assertEqual(env.get('GIT_TERMINAL_PROMPT'), '0',
                                 msg=f'owner={owner} private={private}')

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="test"')
                self.end_headers()

            def log_message(self, *a):
                pass

        httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            env = t.hook_env(False, False, 'x')
            master, slave = pty.openpty()

            def preexec():
                os.setsid()
                fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

            proc = subprocess.Popen(
                ['git', 'ls-remote', 'http://127.0.0.1:%d/repo.git' % port, 'HEAD'],
                stdin=slave, stdout=slave, stderr=slave, env=env,
                preexec_fn=preexec, close_fds=True)
            os.close(slave)

            start = time.monotonic()
            rc = None
            output = bytearray()
            try:
                while time.monotonic() - start < 5:
                    r, _, _ = select.select([master], [], [], 0.2)
                    if r:
                        try:
                            data = os.read(master, 4096)
                        except OSError:
                            data = b''
                        if data:
                            output.extend(data)
                        # EOF on master is not enough to know git finished; keep waiting for exit
                    wpid, status = os.waitpid(proc.pid, os.WNOHANG)
                    if wpid == proc.pid:
                        rc = os.WEXITSTATUS(status) if os.WIFEXITED(status) else -1
                        # drain
                        while True:
                            r, _, _ = select.select([master], [], [], 0.1)
                            if not r:
                                break
                            try:
                                data = os.read(master, 4096)
                            except OSError:
                                break
                            if not data:
                                break
                            output.extend(data)
                        break
            finally:
                if rc is None:
                    try:
                        os.kill(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                try:
                    os.close(master)
                except OSError:
                    pass

            if rc is None:
                self.fail('git ls-remote did not return within 5 seconds (terminal prompt hang)')
            self.assertNotEqual(rc, 0, 'expected non-zero exit code')
            text = output.decode('utf-8', errors='replace')
            self.assertTrue(
                ('terminal prompts disabled' in text) or ('could not read Username' in text),
                'unexpected output: %r' % text)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_shell_box_inherits_git_terminal_prompt_zero(self):
        scope = Path(self.tmp.name) / 'shell-scope.json'
        scope.write_text(json.dumps({'tools': ['Bash'], 'read': [str(self.work)]}), encoding='utf-8')
        task = {'id': 'fix691-shell-box', 'agent': 'agy', 'member': 'member',
                'scope': str(scope), 'worktree': str(self.work), 'repo': str(self.work)}
        out = self.t.shell_box_env(task, ['bwrap'])
        self.assertIn('YB_SHELL_BOX', out)
        argv = shlex.split(out['YB_SHELL_BOX'])
        triples = {tuple(argv[i:i + 3]) for i in range(len(argv) - 2)}
        self.assertIn(('--setenv', 'GIT_TERMINAL_PROMPT', '0'), triples)


if __name__ == '__main__':
    unittest.main()
