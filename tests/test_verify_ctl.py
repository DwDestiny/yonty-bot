"""verify-yonty-bot 的 ctl：start 暴露放假 claude 的目录；doctor 按 PATH 实际解析六个假命令。

Input:  .agents/skills/verify-yonty-bot/ctl 起的一次性临时实例；实例自己的假 claude
Output: unittest 结果
Pos:    tests/ 下按功能放的验证 skill 测试，不连真服务
"""
import json
import os
import subprocess
import sys
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT  # noqa: E402

CTL = ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'ctl'
DOC = ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'features' / 'slash-commands.md'


class VerifyCtlTest(unittest.TestCase):
    def ping(self, run):
        meta = json.loads((Path(run) / 'server.json').read_text(encoding='utf-8'))
        ready = json.loads((Path(run) / 'ready.json').read_text(encoding='utf-8'))
        body = json.dumps({'cmd': 'ping', 'args': {}}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{ready['port']}/cmd", data=body,
                                     headers={'Content-Type': 'application/json', 'X-Yonty-Token': meta['token']})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())

    def test_fake_commands_are_resolved_by_path_and_claude_dir_is_exposed(self):
        """六个假命令都必须能执行且真实路径在临时实例下；claude 去执行位后 doctor 红。文档用 fake_claude_dir。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run = start['run']
        try:
            self.assertTrue(start.get('fake_claude_dir'), 'start 输出要直接给假 claude 所在目录')
            d = self.ping(run)
            names = ('claude', 'lark-cli', 'wecom-cli', 'systemd-run', 'systemctl', 'journalctl')
            self.assertEqual({n: True for n in names}, {n: d['fake_commands'].get(n) for n in names})
            base = os.path.realpath(d['home'] + '/..') + os.sep
            for n in names:
                real = os.path.realpath(d['fake_command_paths'][n])
                self.assertTrue(real.startswith(base), (n, real, base))
            claude = Path(start['fake_claude_dir']) / 'claude'
            claude.chmod(0o644)
            d = self.ping(run)
            self.assertFalse(d['fake_commands']['claude'], 'shutil.which 认执行位，去掉后 claude 不能再算可用')
            self.assertTrue(all(d['fake_commands'][n] for n in names if n != 'claude'))
            r = subprocess.run([str(CTL), 'doctor', '--run', run], capture_output=True, text=True, timeout=30)
            self.assertEqual(1, r.returncode, '假 claude 不可执行时 doctor 要红：' + r.stdout)
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=30)
        doc = DOC.read_text(encoding='utf-8')
        self.assertIn("json.load(sys.stdin)['fake_claude_dir']", doc)
        self.assertIn('chmod a-x "$CLAUDE_DIR/claude"', doc)

    def test_do_list_lists_feature_scenarios(self):
        """ctl --do=list 不启实例也能列出功能地图里可走的场景：文件名、标题和 ctl 操作数。"""
        r = subprocess.run([str(CTL), '--do=list'], capture_output=True, text=True, timeout=30)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        data = json.loads(r.stdout)
        self.assertTrue(data['ok'])
        rows = {x['file']: x for x in data['scenarios']}
        for name in ('slash-commands.md', 'webhook.md', 'event-recording.md'):
            self.assertIn(name, rows)
            self.assertGreater(rows[name]['ctl_commands'], 0, name)
            self.assertTrue((ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'features' / name).exists())


if __name__ == '__main__':
    unittest.main()
