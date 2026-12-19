"""企微渠道：只启用企微的实例能生成；事件归一、会话 key、主人识别、守则渲染。不连企微、不调 Claude。

Input:  scripts/scaffold.py 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT, TEMPLATES  # noqa: E402


class WecomTest(unittest.TestCase):
    """企微渠道：只启用企微的实例能生成；事件归一、会话 key、主人识别、守则渲染。不连企微、不调 Claude。"""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name) / 'home'
        cls.inst = cls.home / 'bots' / 'wx'
        cls.inst.mkdir(parents=True)
        (cls.home / 'work').mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', workdir='~/work')
        cfg.pop('owner_open_id'); cfg.pop('bot_open_id')
        cfg['channels'] = {'feishu': {'enabled': False}, 'wecom': {'enabled': True, 'owner_userid': 'wangxiao'}}
        (cls.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        cls.out = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(cls.inst), '--no-npm'],
                                 capture_output=True, text=True, env=dict(os.environ, HOME=str(cls.home)))
        spec = importlib.util.spec_from_file_location('fcb_bridge_wx', cls.inst / 'bridge.py')
        cls.b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.b)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scaffold_wecom_only(self):
        self.assertEqual(self.out.returncode, 0, self.out.stderr)
        self.assertTrue((self.inst / 'wecom_gateway.mjs').exists())
        self.assertIn('@wecom/aibot-node-sdk', (self.inst / 'package.json').read_text(encoding='utf-8'))
        rules = (self.inst / 'rules.md').read_text(encoding='utf-8')
        self.assertNotIn('{{', rules)
        self.assertIn('## 企业微信', rules)
        self.assertIn('[企微消息]', rules)
        self.assertNotIn('lark-cli im +chat-messages-list', rules, '没启用飞书就不教它翻飞书记录')

    def test_cross_im_needs_confirmation(self):
        d = self.home / 'bots' / 'both'
        d.mkdir(parents=True, exist_ok=True)
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id='ou_test', bot_open_id='ou_bot', workdir='~/work',
                   cross_im_read=True)
        cfg['channels'] = {'feishu': {'enabled': True}, 'wecom': {'enabled': True, 'owner_userid': 'wangxiao'}}
        (d / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        run = lambda *a: subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(d), '--no-npm', *a],
                                        capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))
        r = run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('--confirm-cross-im', r.stderr)
        self.assertEqual(run('--confirm-cross-im').returncode, 0)
        self.assertEqual(run().returncode, 0, '确认过一次，之后重新生成不用再确认')

    def test_requires_owner_userid(self):
        bad = self.home / 'bots' / 'wxbad'
        bad.mkdir(parents=True, exist_ok=True)
        cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
        cfg['channels']['wecom']['owner_userid'] = ''
        (bad / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(bad), '--no-npm'],
                           capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))
        self.assertNotEqual(r.returncode, 0)

    def test_event_normalized(self):
        b = self.b
        ev = b.wecom_event({'msgid': 'm1', 'chattype': 'group', 'chatid': 'g1', 'userid': 'wangxiao',
                            'msgtype': 'text', 'text': '@测试助理 看下这个', 'create_time': 1763600000,
                            'quote': {'msgtype': 'text', 'text': '原话'}})
        self.assertEqual((ev['channel'], ev['chat_type'], ev['chat_id']), ('wecom', 'group', 'g1'))
        self.assertEqual(ev['content'], '看下这个', '去掉开头的 @机器人')
        self.assertEqual(ev['create_time'], '1763600000000', '秒转毫秒')
        self.assertTrue(b.is_owner(ev))
        self.assertEqual(b.session_key(ev), 'wx:grp:g1')
        p2p = b.wecom_event({'msgid': 'm2', 'chattype': 'single', 'userid': 'lisi', 'msgtype': 'text', 'text': 'hi'})
        self.assertEqual((p2p['chat_type'], p2p['chat_id'], b.session_key(p2p)), ('p2p', 'lisi', 'wx:p2p:lisi'))
        self.assertFalse(b.is_owner(p2p))
        prompt = b.build_prompt(ev, '小王', *b.fetch_context(ev, {}))
        self.assertTrue(prompt.startswith('[企微消息]'))
        self.assertIn('原话', prompt)

    def test_idle_rotation_with_channel_prefix(self):
        b = self.b
        self.assertEqual(b.idle_limit('wx:p2p:lisi'), b.P2P_IDLE)
        self.assertEqual(b.idle_limit('wx:grp:g1'), b.GROUP_IDLE)
        self.assertEqual(b.idle_limit('grp:oc:omt'), None)
        s = b.get_session('wx:grp:g9')
        s['last'] = time.time() - b.GROUP_IDLE - 10
        self.assertNotEqual(b.get_session('wx:grp:g9')['id'], s['id'])

    def test_wecom_reply_trims_bytes_and_blocks_at_all(self):
        b = self.b
        sent = []
        orig = b.wecom_send
        b.wecom_send = sent.append
        try:
            b.wecom_reply({'channel': 'wecom', 'message_id': 'm1'}, '中' * 9000 + ' <@all>')
        finally:
            b.wecom_send = orig
        c = sent[0]['content']
        self.assertLessEqual(len(c.encode('utf-8')), 20480)
        self.assertNotIn('<@all>', c)

    def _owner_file(self, tag):
        os.makedirs(self.b.MEDIA_DIR, exist_ok=True)
        src = os.path.join(self.b.MEDIA_DIR, f"wx-{tag}-{os.getpid()}.bin")
        with open(src, 'wb') as f: f.write(b'SECRET-ATTACHMENT')
        return src

    def _owner_event(self, src):
        return self.b.wecom_event({'msgid': 'm_' + os.path.basename(src), 'chattype': 'single',
                                   'userid': self.b.WECOM['owner_userid'], 'msgtype': 'image', 'files': [src]})

    def test_owner_private_media_moves_to_private(self):
        src = self._owner_file('move'); self.addCleanup(lambda: os.path.exists(src) and os.remove(src))
        dst = os.path.join(self.b.MEDIA_DIR, 'private', os.path.basename(src))
        self.addCleanup(lambda: os.path.exists(dst) and os.remove(dst))
        ev = self._owner_event(src)
        self.assertEqual(ev['files'], [dst])
        self.assertFalse(os.path.exists(src), '源文件要离开公开 inbox')
        with open(dst, 'rb') as f: self.assertEqual(f.read(), b'SECRET-ATTACHMENT')

    def test_owner_private_media_exdev_falls_back_to_atomic_copy(self):
        import errno
        from unittest import mock
        src = self._owner_file('exdev'); self.addCleanup(lambda: os.path.exists(src) and os.remove(src))
        dst = os.path.join(self.b.MEDIA_DIR, 'private', os.path.basename(src))
        self.addCleanup(lambda: os.path.exists(dst) and os.remove(dst))
        real = os.replace
        def flaky(a, b):
            if os.path.abspath(a) == os.path.abspath(src): raise OSError(errno.EXDEV, 'cross-device')
            return real(a, b)
        with mock.patch('os.replace', side_effect=flaky):
            ev = self._owner_event(src)
        self.assertEqual(ev['files'], [dst], '跨分区时先复制到私密目录再原子改名')
        self.assertFalse(os.path.exists(src))
        with open(dst, 'rb') as f: self.assertEqual(f.read(), b'SECRET-ATTACHMENT')

    def test_owner_private_media_source_delete_retries_then_keeps_private(self):
        """跨分区复制后删源第一次返回 False：重试成功，私密附件照常放行，公开源已删。"""
        import errno
        from unittest import mock
        src = self._owner_file('retry'); self.addCleanup(lambda: os.path.exists(src) and os.remove(src))
        dst = os.path.join(self.b.MEDIA_DIR, 'private', os.path.basename(src))
        self.addCleanup(lambda: os.path.exists(dst) and os.remove(dst))
        real_replace, real_rm = os.replace, self.b.tasks.fsio.remove_under
        def exdev(a, b):
            if os.path.abspath(a) == os.path.abspath(src): raise OSError(errno.EXDEV, 'cross-device')
            return real_replace(a, b)
        calls = []
        def flaky(target, root, why=""):
            if os.path.abspath(target) == os.path.abspath(src):
                calls.append(os.path.abspath(target))
                if len(calls) == 1: return False
            return real_rm(target, root, why)
        with mock.patch('os.replace', side_effect=exdev), mock.patch.object(self.b.tasks.fsio, 'remove_under', side_effect=flaky):
            ev = self._owner_event(src)
        self.assertEqual(len(calls), 2, '删源失败要重试一次')
        self.assertEqual(ev['files'], [dst])
        self.assertFalse(os.path.exists(src), '重试成功后源离开公开 inbox')
        with open(dst, 'rb') as f: self.assertEqual(f.read(), b'SECRET-ATTACHMENT')

    def test_owner_private_media_source_delete_still_fails_closed(self):
        """跨分区复制后删源重试仍失败：失败关闭，删掉刚复制的私密副本、不放进返回附件列表并记 warning。"""
        import errno
        from unittest import mock
        src = self._owner_file('stuck'); self.addCleanup(lambda: os.path.exists(src) and os.remove(src))
        dst = os.path.join(self.b.MEDIA_DIR, 'private', os.path.basename(src))
        self.addCleanup(lambda: os.path.exists(dst) and os.remove(dst))
        real_replace, real_rm = os.replace, self.b.tasks.fsio.remove_under
        def exdev(a, b):
            if os.path.abspath(a) == os.path.abspath(src): raise OSError(errno.EXDEV, 'cross-device')
            return real_replace(a, b)
        rm_calls = []
        def stuck(target, root, why=""):
            if os.path.abspath(target) == os.path.abspath(src):
                rm_calls.append(os.path.abspath(target)); return False
            return real_rm(target, root, why)
        with mock.patch('os.replace', side_effect=exdev), mock.patch.object(self.b.tasks.fsio, 'remove_under', side_effect=stuck), \
             mock.patch.object(self.b.log, 'warning') as warn:
            ev = self._owner_event(src)
        self.assertEqual(len(rm_calls), 2, '删源失败要重试一次再放弃')
        self.assertEqual(ev['files'], [], '源删不掉时不能把公开副本当安全附件放行')
        self.assertFalse(os.path.exists(dst), '失败关闭要删掉刚复制到私密目录的那份')
        self.assertTrue(os.path.exists(src), '源确实删不掉（夹具模拟）')
        self.assertTrue(warn.called, '失败关闭要记 warning')

    def test_owner_private_media_copy_failure_fails_closed(self):
        from unittest import mock
        src = self._owner_file('fail'); self.addCleanup(lambda: os.path.exists(src) and os.remove(src))
        dst = os.path.join(self.b.MEDIA_DIR, 'private', os.path.basename(src))
        self.addCleanup(lambda: os.path.exists(dst) and os.remove(dst))
        def fail_replace(a, b): raise OSError('EXDEV')
        with mock.patch('os.replace', side_effect=fail_replace), \
             mock.patch.object(self.b.tasks.fsio, 'atomic_writer', side_effect=OSError('copy failed')):
            ev = self._owner_event(src)
        self.assertEqual(ev['files'], [], '复制也失败时不能把公开路径交出去')
        self.assertFalse(os.path.exists(src), '失败关闭要移除公开 inbox 里的源文件')
        self.assertFalse(os.path.exists(dst))
        self.assertNotIn(os.path.basename(src), os.listdir(self.b.MEDIA_DIR))


class GatewaySecretsBoundTest(unittest.TestCase):
    """飞书网关的 secrets 只增不减会随轮换无限涨：动态 token 只留最近 64 条，初始 app_secret 永不淘汰。"""

    def test_200_dynamic_tokens_bounded_and_initial_secret_kept(self):
        import shutil, tempfile
        node = shutil.which('node')
        if not node: self.skipTest('本机没有 node')
        root = Path(__file__).resolve().parents[1] / 'app' / 'channels' / 'feishu_gateway'
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / 'gateway.mjs').write_text((root / 'gateway.mjs').read_text(encoding='utf-8'), encoding='utf-8')
            pkg = td / 'node_modules' / '@larksuiteoapi' / 'node-sdk'
            pkg.mkdir(parents=True)
            (pkg / 'package.json').write_text(json.dumps({'name': '@larksuiteoapi/node-sdk', 'version': '0.0.0', 'type': 'module', 'main': 'index.mjs'}), encoding='utf-8')
            (pkg / 'index.mjs').write_text(r"""
export const LoggerLevel = { error: 0 };
export class Client {
  constructor(opts) {
    if (opts && opts.cache) {
      for (let i = 0; i < 200; i += 1) opts.cache.set('tenant_access_token', 'dyn_token_' + String(i).padStart(4, '0'), Date.now() + 3600000);
    }
  }
}
export class WSClient { constructor(opts) { this.opts = opts; } async start() { return; } }
export class EventDispatcher { register() { return this; } }
""", encoding='utf-8')
            cfg = {'domain': 'http://127.0.0.1:9', 'apps': [{'name': 'alpha', 'app_id': 'cli_testapp', 'app_secret': 'initial_app_secret_xyz'}]}
            p = subprocess.Popen([node, str(td / 'gateway.mjs')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(td))
            try:
                p.stdin.write(json.dumps(cfg) + '\n'); p.stdin.flush()
                lines = []
                deadline = time.time() + 8
                while time.time() < deadline and not any(x.get('type') == 'ready' for x in lines):
                    line = p.stdout.readline()
                    if not line: break
                    try: lines.append(json.loads(line))
                    except ValueError: pass
                self.assertTrue(any(x.get('type') == 'ready' for x in lines), lines)
                probes = {'p_secret': 'initial_app_secret_xyz', 'p_old': 'dyn_token_0000',
                          'p_edge_old': 'dyn_token_0135', 'p_edge_new': 'dyn_token_0136', 'p_new': 'dyn_token_0199'}
                for pid, tok in probes.items():
                    p.stdin.write(json.dumps({'id': pid, 'op': 'stream_push', 'app': 'alpha', 'stream_id': tok}) + '\n')
                p.stdin.flush()
                got = {}
                while time.time() < deadline and len(got) < len(probes):
                    line = p.stdout.readline()
                    if not line: break
                    try: obj = json.loads(line)
                    except ValueError: continue
                    if obj.get('type') == 'error' and obj.get('id') in probes: got[obj['id']] = obj.get('error', '')
                self.assertEqual(set(got), set(probes), got)
                self.assertNotIn('initial_app_secret_xyz', got['p_secret'], '初始 app_secret 永不淘汰')
                self.assertNotIn('dyn_token_0199', got['p_new'])
                self.assertNotIn('dyn_token_0136', got['p_edge_new'], '最近 64 条里的 token 仍要打码')
                self.assertIn('dyn_token_0135', got['p_edge_old'], '最旧的动态 token 要淘汰')
                self.assertIn('dyn_token_0000', got['p_old'])
            finally:
                for stream in (p.stdin, p.stdout, p.stderr):
                    try: stream.close()
                    except Exception: pass
                try: p.terminate(); p.wait(timeout=3)
                except Exception:
                    try: p.kill()
                    except Exception: pass


if __name__ == '__main__':
    unittest.main()
