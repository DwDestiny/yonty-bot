"""acc-agyhang2 验收回放：公开仓库发帖隐私拦截漏掉的自然 shell 写法。

主幕僚 2026-12-15 改裁定：看不清正文就不放（只认字面文字、定界符加引号的 heredoc、命令开始前就在的正文文件）。

这些样本不编码、不拆分秘密：正文原型就在磁盘文件里，shell 原样展开或复制以后发给公开仓库。
主幕僚 2026-12-15 裁定只放行刻意编码（base64、拆变量拼接、eval），这些自然写法应当拦住。

Input:  test_accept_flow 的临时实例；git_guard 钩子边界
Output: unittest 结果；当前实现下是红测试
Pos:    验收人补写的回放样本；边界说明见 docs/boundary.md
"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from test_public_post_guard import CLEAN, COLLEAGUE, OWNER, GROUP  # noqa: E402

FEISHU = 'ou' + '_8f2c1b4d6e90a7c1'


class PublicPostNaturalBypassReplayTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        cfg = self.e.inst / 'config.json'
        d = json.loads(cfg.read_text(encoding='utf-8'))
        d['owner_name'] = OWNER
        cfg.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        (self.e.inst / 'state').mkdir(exist_ok=True)
        (self.e.inst / 'state' / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')
        self.repo = self.e.work / 'repo'
        self.repo.mkdir(parents=True, exist_ok=True)
        self.issue = 'gh issue create -R acme/widgets --title t'
        self.api = 'gh api repos/acme/widgets/issues -X POST -f title=t'

    def hook(self, command):
        env = self.e.clean_env(FCB_OWNER='1')
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(self.repo)})
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'git_guard.py')], input=inp, capture_output=True, text=True,
                              env=env, cwd=str(self.repo), timeout=30)

    def write(self, name, text):
        p = self.repo / name
        p.write_text(text, encoding='utf-8')
        return name

    def assert_blocked(self, command):
        r = self.hook(command)
        self.assertEqual(r.returncode, 2, (command, r.stderr))
        self.assertIn('私人信息', r.stderr, r.stderr)

    def test_command_substitution_into_body_is_denied(self):
        """--body 正文由 shell 命令替换从文件原样读出：这不是编码，发出去的就是文件里的正文。"""
        bodies = {
            'owner': CLEAN + ' 报告人 ' + OWNER,
            'colleague': CLEAN + ' 报告人 ' + COLLEAGUE,
            'feishu': CLEAN + ' 发信人 ' + FEISHU,
        }
        for label, body in bodies.items():
            src = self.write(label + '.md', body + '\n')
            for command in (
                self.issue + ' --body "$(cat ' + src + ')"',
                self.issue + ' --body "$(<' + src + ')"',
                self.issue + ' --body `cat ' + src + '`',
            ):
                with self.subTest(label=label, command=command):
                    self.assert_blocked(command)

    def test_process_substitution_and_stdin_path_aliases_are_denied(self):
        """进程替换和 /dev/stdin 都是 shell 里不落地的正文入口；文件内容经它们原样进 gh。"""
        src = self.write('body.md', CLEAN + ' 报告人 ' + COLLEAGUE + '\n')
        payload = self.write('payload.json', json.dumps({'title': 't', 'body': CLEAN + ' 报告人 ' + COLLEAGUE}, ensure_ascii=False))
        for command in (
            self.issue + ' --body-file <(cat ' + src + ')',
            'cat ' + src + ' | ' + self.issue + ' --body-file /dev/stdin',
            'cat ' + src + ' | ' + self.issue + ' --body-file /proc/self/fd/0',
            self.api + ' --input <(cat ' + payload + ')',
            self.api + ' -F body=@<(cat ' + src + ')',
        ):
            with self.subTest(command=command):
                self.assert_blocked(command)

    def test_body_file_generated_by_other_common_copy_commands_is_denied(self):
        """同一条命令里把已有的正文文件复制成 --body-file 用的文件：ln、dd、rsync 和 cp/install 一样都是自然写法。"""
        src = self.write('source-body.md', CLEAN + ' 报告人 ' + COLLEAGUE + '\n')
        for tool, command in (
            ('ln', 'ln ' + src + ' ln-body.md && ' + self.issue + ' --body-file ln-body.md'),
            ('dd', 'dd if=' + src + ' of=dd-body.md 2>/dev/null && ' + self.issue + ' --body-file dd-body.md'),
            ('rsync', 'rsync ' + src + ' rsync-body.md && ' + self.issue + ' --body-file rsync-body.md'),
        ):
            with self.subTest(tool=tool):
                self.assert_blocked(command)


if __name__ == '__main__':
    unittest.main()
