"""验收回放（commitscan61 r1-308f5c04）：约定7「普通词不误拦」在提交说明扫描上的两处反例。

真 git 推往假公开仓库复现（本地裸仓库 + 假 gh/ssh，临时 HOME）：
1. 普通英文标识符 on_init 被认飞书 ID 推不上去；
2. 本仓库 origin/main 最近 200 条真实提交说明里，通用写法 ~/.claude（无具体用户名）被认私人路径。
约定 7 要求：普通词不误拦，真实 200 条假名字表下不该有误拦。
本文件只复现、不改判法；判法修好后这两条应转绿。
"""
import json
import os
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
HOOK = APP / "hooks" / "git" / "fcb-githook"
OWNER, COLLEAGUE, GROUP = "韩五一", "曹六八", "木星值班群"


class AccCommitScan61Replay(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="acc61-")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.home, self.inst, self.bin = (self.root / x for x in ("home", "inst", "bin"))
        self.state = self.inst / "state"
        for d in (self.home, self.inst, self.bin, self.state, self.inst / "hooks" / "git"):
            d.mkdir(parents=True)
        for f in repo_files("app"):
            if f.is_file() and "__pycache__" not in f.parts:
                rel = f.relative_to(APP)
                if len(rel.parts) == 1 and f.suffix == ".py":
                    shutil.copy(f, self.inst / rel)
                elif rel.parts[0] == "texts":
                    (self.inst / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(f, self.inst / rel)
        os.symlink(APP / "platforms", self.inst / "platforms")
        os.symlink(HOOK, self.inst / "hooks" / "git" / "pre-push")
        os.symlink(APP / "hooks" / "git_guard.py", self.inst / "hooks" / "git_guard.py")
        (self.inst / "config.json").write_text(
            json.dumps({"owner_name": OWNER, "workdir": str(self.root)}, ensure_ascii=False), encoding="utf-8")
        (self.state / "private-names.json").write_text(
            json.dumps({"people": [COLLEAGUE], "groups": [GROUP]}, ensure_ascii=False), encoding="utf-8")
        self.bare, self.repo = self.root / "o.git", self.root / "repo"
        ssh = self.bin / "ssh"
        ssh.write_text('#!/bin/sh\nexec git receive-pack "%s"\n' % self.bare)
        ssh.chmod(0o755)
        gh = self.bin / "gh"
        gh.write_text('#!/bin/sh\necho \'{"visibility":"public"}\'\n')
        gh.chmod(0o755)
        keep = {k: v for k, v in os.environ.items()
                if not k.startswith(("GIT_", "FCB_")) and k not in ("SSH_AUTH_SOCK", "GIT_SSH")}
        self.env = dict(keep, HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                        FCB_CONFIG=str(self.inst / "config.json"), FCB_OWNER="1", GIT_TERMINAL_PROMPT="0")
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false"),
                     ("core.hooksPath", str(self.inst / "hooks" / "git")),
                     ("core.sshCommand", str(ssh)),
                     ("remote.origin.url", "ssh://git@github.com/acme/widgets")):
            self.git("config", k, v)
        self.commit("a", "base\n", "基线\n")
        self.assertEqual(self.git("push", "-q", "origin", "main").returncode, 0)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), *a], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def commit(self, name, text, msg):
        (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", "-f", name)
        r = self.git("commit", "-q", "--allow-empty", "-m", msg)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_plain_identifier_on_init_is_not_a_feishu_id(self):
        self.commit("b", "x\n", "on_init 只在第一次 init 时记一次\n")
        r = self.git("push", "-q", "origin", "HEAD:refs/heads/bot/oninit")
        self.assertEqual(r.returncode, 0, r.stderr)  # 约定7: 普通英文标识符不该按飞书 ID 拦

    def test_real_200_commit_messages_have_no_false_hits(self):
        msgs = subprocess.run(["git", "-C", str(ROOT), "log", "--format=%B%x00", "76f4c935", "-n", "201"],
                              capture_output=True, text=True).stdout
        msgs = [m for m in msgs.split("\x00") if m.strip()][:200]
        if len(msgs) < 200:
            self.skipTest("浅克隆里没有这 200 条历史")   # 固定到验收那天的主线：跟着 origin/main 走，别人以后的提交会让这条变红
        import sys
        sys.path.insert(0, str(APP))
        import wfpath as wf
        cfg = {"owner_name": OWNER}
        names = {"people": [COLLEAGUE], "groups": [GROUP]}
        bad = [(i, wf.commit_msg_hits(m, cfg, names)) for i, m in enumerate(msgs)
               if wf.commit_msg_hits(m, cfg, names)]
        self.assertEqual(bad, [])  # 约定7: 假名字表下真实 200 条不该误拦

    # ---- 英文回执：改法里的换行要是真的换行，不能是字面量 \\n（否则命令行和后面的说明粘在一行，照抄跑不了）----
    def test_english_push_receipt_recipe_uses_real_newlines(self):
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        cfg["language"] = "en"
        (self.inst / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        self.commit("b", "x\n", "fix %s" % OWNER)
        r = self.git("push", "-q", "origin", "HEAD:refs/heads/bot/en-tip")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("\\n", r.stderr)
        self.assertIn("\ngit commit --amend -F", r.stderr)
        self.git("checkout", "-q", "-B", "en-mid", "origin/main")
        self.commit("m1", "1\n", "first %s" % OWNER)
        self.commit("m2", "2\n", "second clean")
        r = self.git("push", "-q", "origin", "HEAD:refs/heads/bot/en-mid")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("\\n", r.stderr)
        self.assertTrue(any(l.startswith("GIT_SEQUENCE_EDITOR=") for l in r.stderr.splitlines()), r.stderr)

    # ---- 收窄后漏拦：真凭据点目录路径在括号、引号、Markdown 链接、汉字旁都要认出来（发帖、合并请求、推送共用一份判法）----
    CRED_PATH_CASES = ("密钥在 ~/.ssh/id_rsa", "备份在（~/.aws/credentials）", "口令在\"~/.gnupg/private-keys-v1.d/x\"",
                       "[密钥](~/.ssh/id_ed25519)", "配置在`~/.kube/config`", "中文紧挨着~/.docker/config.json后面")

    def test_shared_judge_recognises_credential_dot_paths(self):
        sys.path.insert(0, str(APP))
        import wfpath as wf
        cfg = {"owner_name": OWNER}
        names = {"people": [COLLEAGUE], "groups": [GROUP]}
        for s in self.CRED_PATH_CASES:
            with self.subTest(s=s):
                self.assertTrue([h for h in wf.post_private_hits(s, cfg, names) if h[3] == "path"], s)
                self.assertTrue([h for h in wf.commit_msg_hits(s, cfg, names) if h[2] == "path"], s)

    def test_push_blocks_credential_dot_paths(self):
        self.commit("b", "x\n", "更新登录说明\n\n密钥在 ~/.ssh/id_rsa，备份在（~/.aws/credentials）。\n")
        r = self.git("push", "-q", "origin", "HEAD:refs/heads/bot/cred")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("私人路径", r.stderr)
        self.assertEqual(self.git("ls-remote", "--heads", str(self.bare), "refs/heads/bot/cred").stdout, "")

    def test_post_guard_blocks_credential_dot_paths(self):
        body = "更新说明：备份在（~/.aws/credentials），密钥在 ~/.ssh/id_rsa"
        cmd = "gh issue create -R acme/widgets --title t --body " + json.dumps(body, ensure_ascii=False)
        r = subprocess.run([sys.executable, str(self.inst / "hooks" / "git_guard.py")],
                           input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)}),
                           capture_output=True, text=True,
                           env=dict(self.env, FCB_CONFIG=str(self.inst / "config.json"), FCB_OWNER="1"),
                           cwd=str(self.repo), timeout=30)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("私人路径", r.stderr)

    def test_mr_blocks_credential_dot_paths(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import test_platforms
        case = test_platforms.MrPublicPostGuardTest("test_private_hits_next_to_chinese")
        case.setUp()
        try:
            case.visibility("a/b", "PUBLIC")
            argv = case.mr(body=case.CLEAN + "\n\n密钥在 ~/.ssh/id_rsa，备份在（~/.aws/credentials）。\n")
            with self.assertRaises(SystemExit) as c:
                case.t.create_mr(argv)
            self.assertIn("私人路径", str(c.exception.code))
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()
