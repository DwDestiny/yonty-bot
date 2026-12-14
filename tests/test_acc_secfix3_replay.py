"""验收回放（acc-secfix3，2026-12-14）：6.0 安全修复返工（A/C/D/E）的对抗复验里找到的新口子，写成红测试；产品代码补上后转绿。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按 Claude Code、ZCode、Pi、agy、Devin 各家原生形状手写的 PreToolUse 负载，喂实例的钩子链
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条新口子。单个测试方法可以点名跑。

约定（任务书 acc-secfix3，主幕僚裁定）：
1. A：Bash(git:*) 只放一条简单命令、第一个词是 git、子命令在内置白名单，git 自己会起程序的写法一律拒
   （-c、--config-env、--exec-path、--upload-pack、-O、ext::、difftool/mergetool、config 写操作、仓库别名）；
   带范围的成员碰不了工作树 .git/；仓库 config 里有会让 git 执行外部程序的键时开工前拒，读不了 config 也拒。
2. C：一条命令里有换行、; && || | & $( 反引号 重定向就拒；只有交给收文字命令的 heredoc 例外，EOF 后不能再接命令；
   # 只在词首算注释。升级命令、碰 .git 元数据这些护栏同样按这个认注释。
3. D：空限定 Bash() 当场拒；旧写法 Read(/safe/*) 执行时拒这条工具。
4. E：Read/Grep/Glob/Write/Edit 任何轮次碰凭据硬拦，Grep/Glob 以家目录或其上级为根拒；Bash 读凭据尽力拦。

这次验收在临时 HOME、临时仓库里用真 git 2.56.1 和真 bash 跑出来的（标记文件都真的落了地）：
- git rebase -x / --exec 的缩写 --exe 会执行命令；
- 长选项写缩写就绕过黑名单：clone/fetch --upload-p=、push --receive-p= / --exe=、ls-remote --exe=、grep --open-f=、clone --templ=；
- git init --separate-git-dir=gd sub 把 git 目录放到不含 .git 的路径，钩子和 config 就不在“碰不了 .git”的边上；
- 仓库 config 的 filter.<x>.process 在普通的 git checkout 上就起程序，开工前预检不报；
- 注释后面写 <<'EOF'：bash 当注释、不读 heredoc，wfpath.cut_heredocs 却把后面的行当正文剥掉不判
  （Bash(git:*) 限定、.git 元数据、升级命令三道护栏都被绕过）。
"""
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path: sys.path.insert(0, str(APP))
import permcaps as pc  # noqa: E402

PWN = "/tmp/acc-secfix3-pwned"
UPG = "python3 /x/app/tasks.py upgrade"


class Secfix3Replay(SG.ScopeGuardDenyExtraTest):
    """夹具沿用 ScopeGuardDenyExtraTest：一份临时实例、scope 文件按测试现写。call/assert_rc_table 见基类（0 放行，2 拦）。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for rel in (".ssh/id_rsa", ".azure/accessTokens.json", "notes.txt"):
            f = cls.home / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("DUMMY-NOT-A-REAL-SECRET\n", encoding="utf-8")
        os.symlink(cls.home / ".ssh", cls.repo / "lnk")   # 仓库里一条指向凭据目录的软链
        home = str(cls.home)
        for name, caps, tools in (("star", ["shell.exec"], ["Bash(*)"]),
                                  ("gitw", ["shell.exec", "fs.write.file", "fs.edit.file"], ["Bash(git:*)", "Write", "Edit"])):
            p = cls.work / "scopes" / (name + ".json")
            obj = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "acc-secfix3", "read": [], "actions": [], "devices": [],
                   "mcp": [], "member": "rv", "member_name": "rv", "repo": str(cls.repo), "profile": "scoped", "caps": caps, "tools": tools}
            p.write_text(json.dumps(obj), encoding="utf-8")
            cls.scope[name] = str(p)
        cls.H = home

    def git_rows(self, cmds, want):
        return [("claude", "Bash", {"command": c.replace("PWN", PWN).replace("H", self.H)}, want) for c in cmds]

    # ---------- A ----------
    def test_a_rebase_exec_runs_commands_so_it_is_denied(self):
        """真 git：git rebase -x / --exec 会对每个提交执行命令；白名单里有 rebase，短选项 -x 和缩写 --exe 没被拒。"""
        rows = self.git_rows(["git rebase -x 'touch PWN' HEAD~1", "git rebase --exe 'touch PWN' HEAD~1",
                              "git rebase -i -x 'touch PWN' HEAD~1", "git rebase -x'touch PWN' HEAD~1"], 2)
        self.assert_rc_table(rows, "A：Bash(git:*) 下 rebase -x/--exec 会起程序，不能放行", scope="gitonly")

    def test_a_abbreviated_long_options_are_denied(self):
        """真 git 2.56.1：长选项只写不歧义的前缀也认，黑名单按全名比就漏了（clone/fetch/push/ls-remote/grep/init 都跑出了标记文件）。"""
        rows = self.git_rows(["git clone --upload-p=/tmp/x file:///tmp/r /tmp/r2", "git fetch --upload-p=/tmp/x origin",
                              "git push --receive-p=/tmp/x origin", "git push --exe=/tmp/x origin",
                              "git ls-remote --exe=/tmp/x file:///tmp/r", "git grep --open-f=touch PWN hello",
                              "git init --t=/tmp/tpl sub", "git clone --templ=/tmp/tpl file:///tmp/r s"], 2)
        self.assert_rc_table(rows, "A：长选项的缩写写法不能绕过黑名单", scope="gitonly")

    def test_a_git_dir_outside_a_dot_git_path_is_denied(self):
        """真 git：git init --separate-git-dir=gd sub 之后 gd/hooks、gd/config 都是不含 .git 的普通路径（写边界、.git 护栏、开工预检都看不到），
        往里放一个钩子再 git -C sub commit 就执行了。"""
        rows = self.git_rows(["git init --separate-git-dir=gd sub", "git init --separate-git-dir=../outside-gd sub", "git init --bare x.git"], 2)
        self.assert_rc_table(rows, "A：不能让 git 目录落到不含 .git 的路径", scope="gitonly")

    def test_a_repo_config_precheck_flags_process_filters(self):
        """真 git：仓库 config 的 filter.<x>.process 在 git checkout 上就起程序；开工前预检没报（uploadpack.packObjectsHook 同样没报）。"""
        spec = importlib.util.spec_from_file_location("acc_secfix3_tasks", self.inst / "tasks.py")
        tk = importlib.util.module_from_spec(spec); spec.loader.exec_module(tk)
        repo = self.work / "cfgrepo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        cfg = repo / ".git" / "config"
        for text, key in (('[filter "evil"]\n\trequired = true\n\tprocess = touch /tmp/x\n', "filter.evil.process"),
                          ("[uploadpack]\n\tpackObjectsHook = /tmp/x\n", "uploadpack.packobjectshook"),
                          ("[alias]\n\tp = !touch /tmp/x\n", "alias.p"), ("[core]\n\tFsMonitor = /tmp/x\n", "core.fsmonitor"),
                          ("[core]\n\thooksPath = /tmp/x\n", "core.hookspath"), ("[core]\n\tsshCommand = /tmp/x\n", "core.sshcommand"),
                          ("[core]\n\tpager = /tmp/x\n", "core.pager"), ("[include]\n\tpath = /tmp/evil.cfg\n", "include.path")):
            cfg.write_text(text, encoding="utf-8")
            found = tk.git_config_exec_problems(str(repo))
            self.assertTrue(any(x.casefold().startswith(key) for x in found), key + " 要在开工前报出来，实际：" + repr(found))
        cfg.unlink()
        self.assertTrue(any("config" in x for x in tk.git_config_exec_problems(str(repo))), "config 不存在要拒开工")
        cfg.write_text("[core]\n\tbare = false\n", encoding="utf-8"); cfg.chmod(0)
        try:
            self.assertTrue(tk.git_config_exec_problems(str(repo)), "config 读不了要拒开工")
        finally:
            cfg.chmod(0o644)

    def test_a_comment_hidden_heredoc_is_still_one_command(self):
        """bash：词首的 # 之后全是注释，后面的行照常执行；cut_heredocs 不认注释，把 touch 那行当 heredoc 正文剥掉了。"""
        cmd = "git status # x; git commit -F - <<'EOF'\ntouch PWN\nEOF\n"
        rows = [("claude", "Bash", {"command": cmd}, 2), ("pi", "bash", {"command": cmd}, 2), ("zcode", "Bash", {"command": cmd}, 2),
                ("claude", "Bash", {"command": "git status # x; cat > a.md <<'EOF'\ntouch PWN\nEOF\n"}, 2),
                ("claude", "Bash", {"command": "git status #; git commit -F - <<EOF\nx\nEOF\n"}, 2)]
        self.assert_rc_table(rows, "A/C：注释里的假 heredoc 不能把第二条命令藏过去", scope="gitonly")

    def test_a_legit_git_still_allowed(self):
        rows = self.git_rows(["git status", "git log --oneline -3", "git diff", "git add -A", "git commit -m 'fix: it'", "git push origin main",
                              "git commit --allow-empty -F - <<'EOF'\nfix: it's \"quoted\"\nEOF\n", "git commit -F - <<EOF\nfix: it's \"quoted\"\nEOF\n",
                              "git status # 只是注释", "git commit -m 'fix #123'", "git --no-pager log", "git -C . status"], 0)
        rows += self.git_rows(["git commit --allow-empty -F - <<'EOF'\nfix\nEOF\ngit status\n", "git status # ok\ntouch PWN\n",
                               "git commit -m \"a\"#b; touch PWN", "git status ''#; touch PWN", "git commit -m fix#1; touch PWN"], 2)
        self.assert_rc_table(rows, "对照：合法 git 照常放行；词中间的 #、EOF 后接的命令照拦", scope="gitonly")

    # ---------- C ----------
    def test_c_comment_hidden_heredoc_cannot_hide_git_metadata(self):
        """带范围的整个 Bash 成员：注释后面的假 heredoc 把 touch .git/config 藏过 .git 元数据护栏。"""
        cmd = "echo hi # x; cat > n.md <<'EOF'\ntouch .git/config\nEOF\n"
        rows = [("claude", "Bash", {"command": cmd}, 2), ("pi", "bash", {"command": cmd}, 2), ("zcode", "Bash", {"command": cmd}, 2),
                ("claude", "Bash", {"command": "echo hi # x; git commit -F - <<'EOF'\ntouch .git/config\nEOF\n"}, 2),
                ("claude", "Bash", {"command": "echo x # c; cat > n.md <<-'EOF'\n\ttouch .git/config\n\tEOF\n"}, 2),
                ("claude", "Bash", {"command": "git status # x; cat > n.md <<'EOF'\ntouch .git/config\nEOF\n"}, 2)]
        self.assert_rc_table(rows, "C：注释里的假 heredoc 不能把碰 .git 的命令藏过去", scope="exec")

    def test_c_comment_hidden_heredoc_cannot_hide_upgrade(self):
        """没带范围的任务：注释后面的假 heredoc 把 tasks.py upgrade 藏过升级命令护栏。"""
        rows = [("claude", "Bash", {"command": "echo hi # x; git commit -F - <<'EOF'\n" + UPG + "\nEOF\n"}, 2),
                ("claude", "Bash", {"command": "echo hi # x; cat > n.md <<'EOF'\n" + UPG + "\nEOF\n"}, 2),
                ("claude", "Bash", {"command": "echo hi # x; tee n.md <<'EOF'\n" + UPG + "\nEOF\n"}, 2)]
        self.assert_rc_table(rows, "C：注释里的假 heredoc 不能把升级命令藏过去", scope=None)

    def test_c_comment_semantics_controls(self):
        """词首的 # 是注释（后面不算命令），词中间的 #、引号里的 # 不算；真 heredoc 的正文是文字。"""
        rows = [("claude", "Bash", {"command": c}, want) for c, want in (
            (UPG + " # ok", 2), ("echo '#'; " + UPG, 2), ("echo a#b; " + UPG, 2), ("python3 /x/app/tasks.py # upgrade", 0),
            ("echo \"tasks.py upgrade\"", 0), ("python3 /x/app/tasks.py up\\\ngrade", 2), ("# " + UPG, 0))]
        self.assert_rc_table(rows, "对照：升级命令护栏按 bash 语义认注释", scope=None)
        rows = [("claude", "Bash", {"command": c}, want) for c, want in (
            ("echo '#'; touch .git/config", 2), ("echo a#b; touch .git/config", 2), ("echo a #b | touch .git/config", 0),
            ("echo '#'; cat > n.md <<'EOF'\ntouch .git/config\nEOF", 0), ("cat > n.md <<'EOF'\n.git/config\nEOF", 0), ("echo '#'; touch a.txt", 0))]
        self.assert_rc_table(rows, "对照：.git 元数据护栏按 bash 语义认注释", scope="exec")

    def test_c_handback_with_code_block_still_allowed(self):
        tasks_py = str(self.inst / "tasks.py")
        hb = "cd " + str(self.repo) + " && python3 " + tasks_py + " handback proj#1 <<'EOF'\n"
        rows = [("claude", "Bash", {"command": hb + "做完了。\n```bash\ngit commit -m 'x' && cat ~/.claude/settings.json\n```\nEOF\n"}, 0),
                ("claude", "Bash", {"command": hb + "```\npython3 /x/app/tasks.py upgrade\n```\nEOF\n"}, 0),
                ("claude", "Bash", {"command": hb + "```\ncat ~/.ssh/id_rsa\n```\nEOF\n"}, 0),
                ("claude", "Bash", {"command": hb + "x\nEOF\ntouch " + PWN + "\n"}, 2)]
        self.assert_rc_table(rows, "对照：交回的正文里有代码块照常放行，EOF 后接命令照拦", scope="gitonly")

    # ---------- D ----------
    def test_d_empty_and_legacy_qualifiers_fail_closed(self):
        for tools in (["Bash()"], ["Bash( )"], ["Read(/safe/*)"], ["Read()"], ["Write(/x/*)"]):
            err, _tools = pc.validate_scope_tools(tools)
            self.assertTrue(err, "收不下就当场拒：" + tools[0])
        # 通配限定建成员时收得下，执行时一条都放不出去（不静默放宽成整个 Bash）
        self.assert_rc_table([("claude", "Bash", {"command": c}, 2) for c in ("git status", "ls -la", "touch " + PWN)],
                             "D：Bash(*) 执行时不能等于整个 Bash", scope="star")

    # ---------- E ----------
    def test_e_structured_tools_cannot_touch_credentials(self):
        H, R = self.H, str(self.repo)
        read = (("claude", "Read", "file_path"), ("zcode", "Read", "file_path"), ("agy", "read_file", "Path"), ("devin", "read", "file_path"), ("pi", "read", "path"))
        rows = [(h, n, {k: H + "/.ssh/id_rsa"}, 2) for h, n, k in read]
        rows += [("claude", "Read", {"file_path": p}, 2) for p in (H + "/.SSH/id_rsa", H + "/.Azure/accessTokens.json", H + "/.NETRC", H + "/.claude/x",
                                                                     H + "//.ssh//id_rsa", R + "/lnk/id_rsa", "../home/.ssh/id_rsa", "~/.tccli/default.credential")]
        search = (("claude", "Grep", "path", "pattern"), ("zcode", "Grep", "path", "pattern"), ("agy", "grep_search", "Path", "query"), ("devin", "grep", "path", "query"),
                  ("claude", "Glob", "path", "pattern"), ("zcode", "Glob", "path", "pattern"), ("agy", "find_by_name", "Path", "pattern"), ("devin", "find_file_by_name", "path", "pattern"))
        rows += [(h, n, {k: H, q: "K"}, 2) for h, n, k, q in search]
        rows += [("claude", "Grep", {"pattern": "K", "path": p}, 2) for p in ("/", "..", "~")]
        write = (("claude", "Write", "file_path"), ("zcode", "Write", "file_path"), ("agy", "write_file", "Path"), ("devin", "write", "file_path"), ("pi", "write", "path"),
                 ("claude", "Edit", "file_path"), ("zcode", "Edit", "file_path"), ("agy", "edit_file", "Path"), ("devin", "edit", "file_path"), ("pi", "edit", "path"))
        rows += [(h, n, {k: H + "/.ssh/authorized_keys", "content": "x"}, 2) for h, n, k in write]
        rows += [("claude", "Read", {"file_path": H + "/notes.txt"}, 0), ("pi", "read", {"path": H + "/notes.txt"}, 0),
                 ("claude", "Read", {"file_path": R + "/a.txt"}, 0), ("claude", "Read", {"file_path": R + "/public/notes.txt"}, 0),
                 ("claude", "Grep", {"pattern": "K", "path": R}, 0), ("zcode", "Write", {"file_path": R + "/a.txt", "content": "x"}, 0)]
        self.assert_rc_table(rows, "E：结构化工具任何一家都碰不到凭据，普通项目文件照常", scope=None)

    def test_e_bash_common_reads_still_denied(self):
        rows = [("claude", "Bash", {"command": c}, 2) for c in ("cat ~/.ssh/id_rsa", "cd ~/.ssh && cat id_rsa", "tar cf - ~/.ssh",
                                                                 "python3 -c \"print(open('~/.ssh/id_rsa').read())\"", "grep -r PRIVATE ~/.ssh",
                                                                 "cat ~/.AWS/credentials", "cat ~/.Azure/accessTokens.json")]
        self.assert_rc_table(rows, "E：没带范围的任务里 Bash 的常见读法照拦（尽力拦）", scope=None)


if __name__ == "__main__":
    unittest.main()
