"""6.9.1 体验收口：双开竞态、断管日志、/perms revoke 不存在的人、活跃对话轮派活标题、本机 CLI 包目录误拦。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 IM，不连任何真服务）；临时目录里仿 npm 包安装形状的 cli.js 和软链
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#691 返工：补齐上一轮漏提交的点名测试并收紧包目录特征）
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'


def load_agents():
    """按路径加载一份 agents.py（同一进程里别的实例不吃 sys.modules）。"""
    name = 'yb_test_fix691_' + uuid.uuid4().hex[:8]
    spec = importlib.util.spec_from_file_location(name, APP / 'agents.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


class Fix691UxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='yb-fix691-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def pkg_cli(self, rel):
        """造一份 npm 包里的脚本入口（可执行），返回真实路径。"""
        d = os.path.join(self.tmp, rel)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, 'cli.js')
        with open(p, 'w', encoding='utf-8') as f: f.write('#!/usr/bin/env node\nconsole.log("9.9.9")\n')
        os.chmod(p, 0o755)
        return p

    def alias_link(self, name, target):
        d = os.path.join(self.tmp, 'bin'); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        os.symlink(target, p)
        return p

    # ---------- A1 ----------
    def test_bridge_main_exits_cleanly_before_starting_channels_when_ident_busy(self):
        """双开竞态：开头 ident_connects 没连上、随后 ident_start 发现服务在跑：立刻退出，不启渠道、不抛 Traceback。"""
        e = Inst(self); b = e.b
        busy = e.t.tr('bridge.cli_already_running')
        started = []
        err = io.StringIO()

        def ident_start(): raise RuntimeError(busy)
        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.object(b, 'ident_connects', lambda *a, **k: False))
            st.enter_context(mock.patch.object(b, 'ident_start', ident_start))
            st.enter_context(mock.patch.object(b.channels, 'start', lambda stopping: started.append('channels.start')))
            st.enter_context(mock.patch.object(b.channels, 'loops', lambda: [lambda: None]))
            st.enter_context(mock.patch.object(b, 'TASKS_ON', False))
            st.enter_context(mock.patch.object(b, 'feishu_gateway_note_unavailable', lambda: None))
            st.enter_context(mock.patch.object(b, 'task_loop', lambda stopping: None))
            st.enter_context(mock.patch.object(b, 'hook_reload', lambda: None))
            st.enter_context(mock.patch.object(b.signal, 'signal', lambda *a, **k: None))
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    b.main()
        self.assertEqual([], started, 'ident 忙时先占套接字，不启渠道')
        self.assertEqual(busy, str(cm.exception.code), '退出时给一句人话（命令行退出码为 1），不带 Traceback')
        self.assertNotIn('Traceback', err.getvalue())

    def test_ident_serve_broken_pipe_logs_no_exception(self):
        """对方断开后回执：ident_serve / ident_reply 只记 debug，不走 log.exception（不把断管当服务故障）。"""
        e = Inst(self); b = e.b
        a, c = socket.socketpair(socket.AF_UNIX)
        self.addCleanup(c.close)
        a.sendall(json.dumps({'op': 'whoami'}).encode() + b'\n')
        a.close()
        with mock.patch.object(b.log, 'exception') as exc, mock.patch.object(b.log, 'debug') as dbg:
            b.ident_serve(c)
        self.assertFalse(exc.called, '断管不是服务故障，不记 exception')
        self.assertTrue(dbg.called, '断管留一条 debug')

        a2, c2 = socket.socketpair(socket.AF_UNIX)
        self.addCleanup(c2.close)
        a2.close()
        with mock.patch.object(b.log, 'exception') as exc2, mock.patch.object(b.log, 'debug') as dbg2:
            b.ident_reply(c2, {'ok': 'x'})
        self.assertFalse(exc2.called, 'ident_reply 断管也不记 exception')
        self.assertTrue(dbg2.called)

    # ---------- A2 ----------
    def test_perms_revoke_nonexistent_member_no_contradictory_copy(self):
        """/perms revoke 不存在的人 1：只说不存在和写法，不说“档案不在了”这种自相矛盾的话。"""
        e = Inst(self)
        text = '/perms revoke 不存在的人 1'
        said = e.b.perm_command(e.ev(text), text, True)
        self.assertIn('不存在的人', said)
        self.assertIn('/perms revoke 主体 序号', said)
        self.assertNotIn('档案不在了', said)

    # ---------- A3 ----------
    def test_copy_original_title_rejected_under_active_chat_turn(self):
        """活跃对话轮里派子任务：标题照抄主人这一轮原话被拒；压成的一句话短目标照常建得出来。"""
        e = Inst(self); t = e.t
        chat = e.task(title='和负责人的对话', member='负责人', thing='成员-临时-proj-1')
        t.update(chat['id'], _force=True, chat=True, status='running')
        words = '把登录页的扫码登录补上，顺便把过期的二维码提示也改清楚。'
        t.inbox_add(chat['id'], '小王', True, words)
        fields = dict(repo=str(e.repo), brief='b', status='approved', member='负责人', thing='成员-临时-proj-1',
                      requester=chat['requester'], origin=chat['origin'], tree={'parent': chat['id']})
        with self.assertRaises(ValueError) as cm:
            t.create(title=words, **fields)
        self.assertIn('照抄', str(cm.exception))
        child = t.create(title='修扫码登录', **fields)
        self.assertEqual('修扫码登录', child['title'])

    # ---------- A4 ----------
    def test_blocked_harness_arbitrary_symlink_to_cli_js_package(self):
        """禁某家时，任意别名软链指向它的 npm 包 cli.js 要拦住；父目录里碰巧带 devin/zcode/antigravity 的独立程序零误拦。"""
        ag = load_agents()
        pkgs = {
            'claude': self.pkg_cli('node_modules/@anthropic-ai/claude-code'),
            'pi': self.pkg_cli('node_modules/@earendil-works/pi-coding-agent'),
            'agy': self.pkg_cli('node_modules/@google/antigravity'),
            'zcode': self.pkg_cli('node_modules/zcode'),
        }
        links = {n: self.alias_link('alias-' + n, p) for n, p in pkgs.items()}
        no_cfg = {'tasks': {}}   # 不给实例配置，只看 YCP_BLOCKED_HARNESSES
        for name, link in links.items():
            with self.subTest(blocked=name), mock.patch.dict(os.environ, {'HOME': self.tmp, 'YCP_BLOCKED_HARNESSES': name}):
                self.assertTrue(ag.is_blocked_harness(link, no_cfg), f'禁 {name} 时任意别名软链指向包里的 cli.js 要拦')
                self.assertTrue(ag.is_blocked_harness('x', no_cfg, {'bin': link}), '配置 bin 指到软链也要拦')
                self.assertTrue(ag.is_blocked_harness('x', no_cfg, {'cmd': [link, '-p', 'hi']}), 'cmd 第一个词指到软链也要拦')
        with mock.patch.dict(os.environ, {'HOME': self.tmp, 'YCP_BLOCKED_HARNESSES': 'claude,pi,agy'}):
            self.assertFalse(ag.is_blocked_harness(links['zcode'], no_cfg), '没禁的 zcode 包任意软链照常可用')
        for blocked, path in (('devin', '/home/devin/bin/codex'), ('devin', '/home/devin/bin/claude'),
                              ('zcode', '/home/devin/bin/claude'), ('zcode', '/tmp/zcode/bin/pi'),
                              ('agy', '/tmp/antigravity/bin/pi'), ('antigravity', '/tmp/antigravity/bin/pi')):
            with self.subTest(blocked=blocked, path=path), mock.patch.dict(os.environ, {'HOME': self.tmp, 'YCP_BLOCKED_HARNESSES': blocked}):
                self.assertFalse(ag.is_blocked_harness(path, no_cfg), f'只禁 {blocked} 时 {path} 是独立命名的程序，不许按父目录误拦')
        lines = len((APP / 'agents_discover.py').read_text(encoding='utf-8').splitlines())
        self.assertLessEqual(lines, 600, f'app/agents_discover.py 要 <= 600 行，现在是 {lines}')


if __name__ == '__main__':
    unittest.main()
