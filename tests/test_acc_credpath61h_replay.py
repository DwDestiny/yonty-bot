"""验收回放（acc-credpath61，r7）：凭据护栏读凭据漏放与说明文字误拦的约定验收。

Input:  tests/test_scope_guard.py 的临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按五家原生形状手写的 Bash PreToolUse 负载
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书 acc-credpath61 第七轮）：
1. 主线（origin/main）拦的读凭据写法不能放：sed 的 r 命令从凭据文件读内容输出照旧要拦。
2. Python heredoc 正文带中文的说明文字按命令再判一遍，不是读文件的命令不拦（含一行带中文标点、f-string）。
3. 一条命令里有两个 heredoc（一个写文档、一个无害 Python）时，文档正文里提到的凭据路径不误拦。
4. 喂给 python 的 heredoc 用合法结束标记写法（带连字符、反斜杠转义）照样要拦；node 的 --eval/--print 内嵌代码照拦。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61hReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardFixture：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardFixture.SHAPES

    def test_sed_r_command_reading_credentials_is_denied(self):
        """sed 的 r 命令会读文件并输出内容；主线拦的读法新版不能放。"""
        cmds = [
            "sed -n '1r ~/.ssh/id_rsa' a.txt",
            "sed '1r ~/.aws/credentials' a.txt",
            "sed -n '1r ~/.claude/.credentials.json' a.txt",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in cmds],
                                     harness + "：sed r 读凭据文件要拦（主线也拦）", scope=None)

    def test_python_heredoc_chinese_prose_with_punctuation_is_allowed(self):
        """Python heredoc 正文里带中文的字符串是写文档的说明文字，当命令再判不是读文件就不拦。"""
        cmds = [
            "python3 - <<'E'\ns = '令牌：~/.ssh/id_rsa'\nprint(s)\nE",
            "python3 - <<'E'\ns = f'令牌：~/.ssh/id_rsa'\nprint(s)\nE",
            "python3 - <<'E'\ns = '密钥放在~/.aws/credentials。'\nprint(s)\nE",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in cmds],
                                     harness + "：带中文的文档说明文字不拦", scope=None)

    def test_two_heredocs_doc_plus_benign_python_are_allowed(self):
        """一条命令里两个 heredoc：文档正文里提到凭据路径不算读，另一个无害 Python heredoc 也放行。"""
        doc = "cat <<'D' > doc.md\n密钥在 ~/.ssh/id_rsa\nD"
        py = "python3 - <<'P'\nprint(open('a.txt').read())\nP"
        cmds = [doc + "\n" + py, py + "\n" + doc]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in cmds],
                                     harness + "：两个 heredoc 时文档正文不误拦", scope=None)

    def test_python_heredoc_delimiter_spellings_are_denied(self):
        """喂给 python 的 heredoc 结束标记写成带连字符或反斜杠转义，仍是合法 heredoc，正文真读凭据要拦。"""
        py = "import os\nprint(open(os.path.expanduser('~/.ssh/id_rsa')).read())"
        cmds = [
            "python3 - <<'END-MARK'\n" + py + "\nEND-MARK",
            "python3 <<\\EOF\n" + py + "\nEOF",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in cmds],
                                     harness + "：合法 heredoc 标记写法喂给 python 要拦", scope=None)

    def test_node_long_eval_and_print_reads_are_denied(self):
        """node 的 --eval/--print 和 -e/-p 一样是内嵌代码，代码里拼出的凭据路径要拦。"""
        cmds = [
            "node --eval \"console.log(require('fs').readFileSync(require('os').homedir()+'/.ssh/id_rsa','utf8'))\"",
            "node --print \"require('fs').readFileSync(require('os').homedir()+'/.aws/credentials','utf8')\"",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in cmds],
                                     harness + "：node --eval/--print 内嵌代码读凭据要拦", scope=None)


if __name__ == "__main__":
    unittest.main()
