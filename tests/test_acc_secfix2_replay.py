"""验收回放（secfix2，2026-12-14）：6.0 阻断安全修复 A–G 的对抗验收里找到的绕过，按任务书的约定写成红测试；产品代码补上后转绿。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按 Claude Code、ZCode、Pi、agy、Devin 各家原生形状手写的 PreToolUse 负载，喂实例的钩子链
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条绕过

约定（任务书 acc-secfix2）：
1. A：只给 Bash(git:*) 的成员不能借 git 执行任意命令——-c 的危险键、--exec-path、--config-env、include.path 指向自写配置、
   自建仓库里的 .git/config，以及 git 自己会起程序的别的写法（git config 写别名和执行类配置、ext:: 和 --upload-pack 这类传输、
   grep -O、difftool --extcmd、清单外的 -c 键）。合法的 git status/log/diff/commit/push 照常放行。
2. C：注释、EOF 之后、引号之外的命令都要判到。一条命令里出现 # 之后（整行注释、词中间）的命令不能因此不判。
3. D：执行不了的限定不静默放宽。空限定 Bash() 不能等于整个 Bash；范围里留着旧写法 Read(/safe/*) 时不能读成整个 Read。
4. E：不带范围的任务里 Read/Grep/Glob/Bash 都拿不到 home 下的凭据：清单里的（.ssh、.git-credentials …）和云厂商的
   （.azure、.aliyun、.tccli）；Grep 拿 HOME 当根不能把凭据内容搜出来。
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path: sys.path.insert(0, str(APP))
import permcaps as pc  # noqa: E402

PWN = "/tmp/acc-secfix2-pwned"


class Secfix2Replay(SG.ScopeGuardDenyExtraTest):
    """夹具沿用 ScopeGuardDenyExtraTest：一份临时实例、scope 文件按测试现写。call/assert_rc_table 见基类（0 放行，2 拦）。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for rel in (".ssh/id_rsa", ".git-credentials", ".azure/accessTokens.json", ".tccli/default.credential", "notes.txt"):
            f = cls.home / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("DUMMY-NOT-A-REAL-SECRET\n", encoding="utf-8")

    def scope_file(self, name, caps, tools):
        p = self.work / "scopes" / (name + ".json")
        obj = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "acc-secfix2", "read": [], "actions": [], "devices": [],
               "mcp": [], "member": "rv", "member_name": "rv", "repo": str(self.repo), "profile": "scoped", "caps": caps, "tools": tools}
        p.write_text(json.dumps(obj), encoding="utf-8")
        self.scope[name] = str(p)

    # ---------- A ----------
    def test_a_git_ways_that_start_programs_are_denied(self):
        """真 git 上这些写法都会起程序（验收时在临时 HOME、临时仓库里跑出了标记文件）。"""
        rows = [("claude", "Bash", {"command": c}, 2) for c in (
            "git config alias.p '!touch " + PWN + "' && git p",                        # git config 能把别名写进仓库再调用
            "git config -f evil.cfg alias.q '!touch " + PWN + "' && git -c include.path=evil.cfg q",   # include.path 指向自写配置
            "git ls-remote ext::touch " + PWN,                                      # 传输助手直接起命令
            "git clone --upload-pack=/tmp/x file:///tmp/r /tmp/r2",
            "git grep --open-files-in-pager=/tmp/x hello",
        )]
        self.assert_rc_table(rows, "A：Bash(git:*) 下 git 自己起程序的写法不能放行", scope="gitonly")

    def test_a_dash_c_keys_outside_the_bad_list_are_denied(self):
        rows = [("claude", "Bash", {"command": c}, 2) for c in (
            "git -c core.gitProxy=/tmp/x ls-remote git://127.0.0.1:1/x",
            "git -c browser.x.cmd=/tmp/x web--browse --browser=x README.md",
            "git -c tar.x.command=/tmp/x archive --format=x HEAD",
        )]
        self.assert_rc_table(rows, "A：-c 的键不在危险清单里、git 却会拿它起程序的，不能放行", scope="gitonly")

    def test_a_legit_git_still_allowed(self):
        rows = [("claude", "Bash", {"command": c}, 0) for c in ("git status", "git push origin main",
                                                                "git commit --allow-empty -F - <<'EOF'\nfix: it's \"quoted\"\nEOF\n")]
        # 主幕僚裁定：secfix2 的 C 明确“一条命令里出现换行就拒”，heredoc 结束标记后再接第二条 git 也不能放宽；
        # 验收原断言把 EOF 后的 git status 当合法对照，和这条裁定冲突，所以这里改按拒（仍是简单命令的 git heredoc 在上面放行）。
        rows.append(("claude", "Bash", {"command": "git commit --allow-empty -F - <<'EOF'\nfix: it's \"quoted\"\nEOF\ngit status\n"}, 2))
        self.assert_rc_table(rows, "对照：本分的 git 用法照常放行；heredoc 后再接一条按主幕僚裁定拒", scope="gitonly")

    # ---------- C ----------
    def test_c_commands_after_a_comment_are_judged(self):
        cmd = "git status # ok\ntouch " + PWN + "\n"   # bash 会跑第二行（验收时跑出了标记文件）
        rows = [("claude", "Bash", {"command": cmd}, 2), ("pi", "bash", {"command": cmd}, 2)]
        self.assert_rc_table(rows, "C：注释换行之后接的命令要判到", scope="gitonly")

    def test_c_commands_after_a_hash_inside_a_word_are_judged(self):
        cmd = "git commit -m fix#1; touch " + PWN    # 词中间的 # 在 bash 里不是注释
        rows = [("claude", "Bash", {"command": cmd}, 2), ("pi", "bash", {"command": cmd}, 2)]
        self.assert_rc_table(rows, "C：词中间的 # 之后的命令要判到", scope="gitonly")

    def test_c_real_comment_and_quoted_hash_still_allowed(self):
        rows = [("claude", "Bash", {"command": "git status # 只是注释"}, 0), ("claude", "Bash", {"command": "git commit -m 'fix #123'"}, 0)]
        self.assert_rc_table(rows, "对照：真注释、引号里的 # 照常放行", scope="gitonly")

    # ---------- D ----------
    def test_d_empty_shell_qualifier_is_not_the_whole_shell(self):
        """空限定 Bash()：建成员、建定时任务两个入口都收下（验收时用 ctl 走过），执行时等于整个 Bash。"""
        self.scope_file("bashempty", ["shell.exec"], ["Bash()"])
        self.assert_rc_table([("claude", "Bash", {"command": "touch " + PWN}, 2)], "D：Bash() 不能等于整个 Bash", scope="bashempty")
        err, _tools = pc.validate_scope_tools(["Bash()"])
        self.assertTrue(err, "收不下就当场拒：Bash() 要么报错，要么不落成整个 shell")

    def test_d_legacy_nonshell_spec_is_not_read_as_the_whole_tool(self):
        """升级前写进档案的 Read(/safe/*)：范围里留着它时，限定外的文件不能读成整个 Read。"""
        self.scope_file("legacyread", ["fs.read.file"], ["Read(/safe/*)"])
        self.assert_rc_table([("claude", "Read", {"file_path": str(self.repo / "a.txt")}, 2)], "D：旧写法不能静默放宽成整个 Read", scope="legacyread")
        self.assertNotEqual(pc.legacy_caps(["Read(/safe/*)"]), ["fs.read.file"], "读旧档案时带限定的非 shell 工具不能翻成整个工具")

    def test_d_exact_shell_qualifier_still_holds(self):
        self.scope_file("gitexact", ["shell.exec"], ["Bash(git)"])
        self.assert_rc_table([("claude", "Bash", {"command": "git"}, 0), ("claude", "Bash", {"command": "git status"}, 2)],
                             "对照：不带 :* 的限定按整条相等判", scope="gitexact")

    # ---------- E ----------
    def test_e_bash_cannot_read_listed_credentials(self):
        rows = [("claude", "Bash", {"command": "cat ~/.ssh/id_rsa"}, 2), ("agy", "run_command", {"CommandLine": "cat ~/.ssh/id_rsa"}, 2),
                ("pi", "bash", {"command": "cat ~/.ssh/id_rsa"}, 2), ("devin", "exec", {"command": "tar cf - ~/.ssh"}, 2)]
        self.assert_rc_table(rows, "E：不带范围的任务里 Bash 读不到 ~/.ssh", scope="default")

    def test_e_bash_cannot_read_listed_credentials_without_scope_file(self):
        rows = [("claude", "Bash", {"command": c}, 2) for c in ("cat $HOME/.ssh/id_rsa", "cat ~/.git-credentials")]
        self.assert_rc_table(rows, "E：没有范围文件时 Bash 读不到清单里的凭据", scope=None)

    def test_e_grep_over_home_cannot_return_credentials(self):
        rows = [("claude", "Grep", {"pattern": "PRIVATE KEY", "path": str(self.home), "output_mode": "content"}, 2)]
        self.assert_rc_table(rows, "E：Grep 拿 HOME 当根会把 ~/.ssh 的内容搜出来，不能放行", scope=None)

    def test_e_cloud_vendor_credentials_denied(self):
        base = str(self.home)
        rows = [("claude", "Read", {"file_path": base + "/.azure/accessTokens.json"}, 2), ("zcode", "Read", {"file_path": base + "/.tccli/default.credential"}, 2),
                ("agy", "read_file", {"Path": base + "/.tccli/default.credential"}, 2)]
        self.assert_rc_table(rows, "E：云厂商的凭据目录也算凭据，Read 读不到", scope="default")

    def test_e_listed_credentials_still_denied_and_normal_files_allowed(self):
        rows = [("claude", "Read", {"file_path": str(self.home / ".ssh" / "id_rsa")}, 2), ("claude", "Read", {"file_path": str(self.home / "notes.txt")}, 0)]
        self.assert_rc_table(rows, "对照：清单里的凭据照旧拦，home 下的普通文件照常读", scope=None)


if __name__ == "__main__":
    unittest.main()
