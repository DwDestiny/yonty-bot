"""命令行上手向导：固定步骤、非交互答案、凭据保密和失败重试的行为测试。

Input:  scripts/setup.py；临时目录里的假 claude/lark-cli/系统命令；注入的假 IM 校验和 scaffold
Output: unittest 结果
Pos:    tests/ 下的行为测试；不联网、不起真智能体、不连真 IM
"""
import contextlib
import errno
import fcntl
import hashlib
import importlib.util
import inspect
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sp = importlib.util.spec_from_file_location("yb_setup_wizard_test", ROOT / "scripts" / "setup.py")
S = importlib.util.module_from_spec(sp)
sp.loader.exec_module(S)


def exe(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


CLAUDE = r'''#!%s
import json, os, sys
from pathlib import Path
root = Path(sys.argv[0]).resolve().parent.parent
with open(root / "calls.jsonl", "a", encoding="utf-8") as f: f.write(json.dumps({"cmd": "claude", "args": sys.argv[1:]}) + "\n")
if sys.argv[1:] == ["auth", "status"]:
    if (root / "claude.loggedin").exists():
        print("Logged in as owner")
        raise SystemExit(0)
    print("Not logged in. Run claude auth login", file=sys.stderr)
    raise SystemExit(1)
if sys.argv[1:] == ["auth", "login"]:
    print("wizard must not run this", file=sys.stderr)
    raise SystemExit(99)
raise SystemExit(0)
'''

LARK = r'''#!%s
import json, os, sys
from pathlib import Path
root = Path(sys.argv[0]).resolve().parent.parent
env = {k: os.environ.get(k, "") for k in ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")}
with open(root / "calls.jsonl", "a", encoding="utf-8") as f: f.write(json.dumps({"cmd": "lark-cli", "args": sys.argv[1:], "env": env}) + "\n")
args = sys.argv[1:]
home = Path(os.environ.get("HOME", str(root / "home")))
cf = (Path(env["LARKSUITE_CLI_CONFIG_DIR"]) if env["LARKSUITE_CLI_CONFIG_DIR"] else home / ".lark-cli") / "config.json"
if os.environ.get("FAIL_INIT") and args[:2] == ["config", "init"]: sys.stderr.write("lark-cli refused on purpose"); sys.exit(3)
if args[:2] == ["config", "init"]:
    app = ""
    for i, x in enumerate(args):
        if x == "--app-id" and i + 1 < len(args): app = args[i + 1]
    secret = sys.stdin.read().strip()
    cf.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(cf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump({"appId": app, "appSecret": secret}, f)
    print("ok")
    raise SystemExit(0)
if args[:2] == ["config", "show"]:
    if not cf.exists(): raise SystemExit(1)
    d = json.loads(cf.read_text(encoding="utf-8")); d["appSecret"] = "****"
    print(json.dumps(d))
    print("Config file path: " + str(cf))
    raise SystemExit(0)
if args[:2] == ["auth", "status"]:
    if cf.exists():
        print(json.dumps({"identities": {"user": {"available": True, "openId": "ou_owner", "userName": "Owner"}}}))
    else:
        print(json.dumps({"identities": {"user": {"available": False}}}))
    raise SystemExit(0)
if args and args[0] == "api":
    print("ou_bot")
    raise SystemExit(0)
raise SystemExit(0)
'''


CLAUDE_JSON_YES = '{\n  "loggedIn": true,\n  "authMethod": "claude_ai",\n  "apiProvider": "firstParty",\n  "email": "owner@example.invalid"\n}\n'   # 真机上 claude auth status 的写法：JSON
CLAUDE_JSON_NO = '{"loggedIn": false, "authMethod": "NONE", "apiProvider": "firstParty"}\n'
CLAUDE_JSON = r'''#!%s
import json, sys
from pathlib import Path
root = Path(sys.argv[0]).resolve().parent.parent
with open(root / "calls.jsonl", "a", encoding="utf-8") as f: f.write(json.dumps({"cmd": "claude", "args": sys.argv[1:]}) + "\n")
if sys.argv[1:] == ["auth", "status"]:
    print(Path(sys.argv[0]).with_suffix(".auth").read_text(encoding="utf-8")); raise SystemExit(0)
if sys.argv[1:] == ["auth", "login"]:
    print("wizard must not run this", file=sys.stderr)
    raise SystemExit(99)
raise SystemExit(0)
'''

AGY_TWO_MODELS = r'''#!%s
import sys
if sys.argv[1:] == ["models"]:
    print("gemini-a\tGemini A\ngemini-b\tGemini B")
    raise SystemExit(0)
raise SystemExit(1)
'''


def tree(base, touched=True):
    """一个目录逐字节的样子：每个文件的正文指纹、inode、时间、权限，软链的指向，目录的 inode 和时间。不跟着软链走。
    touched=False 时只比正文、权限、修改时间和软链指向（从备份拷回来的文件 inode 和目录时间必然会变）。"""
    out = {}
    for d, dirs, files in os.walk(base, followlinks=False):
        out[os.path.relpath(d, base) + "/"] = ("dir", os.stat(d).st_ino, os.stat(d).st_mtime_ns) if touched else ("dir",)
        for n in sorted(dirs + files):
            p, rel = os.path.join(d, n), os.path.relpath(os.path.join(d, n), base)
            if os.path.islink(p): out[rel] = ("link", os.readlink(p))
            elif os.path.isfile(p):
                st = os.stat(p)
                with open(p, "rb") as f: body = hashlib.sha256(f.read()).hexdigest()
                out[rel] = ("file", body, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, stat.S_IMODE(st.st_mode)) if touched else ("file", body, st.st_mtime_ns, stat.S_IMODE(st.st_mode))
    return out


class SetupWizardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="yb-setup-test-")
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"; self.bin.mkdir()
        self.home = self.root / "home"; self.home.mkdir()
        (self.root / "claude.loggedin").write_text("1", encoding="utf-8")
        exe(self.bin / "claude", CLAUDE % sys.executable)
        exe(self.bin / "lark-cli", LARK % sys.executable)
        for name in ("git", "bwrap", "systemd-run"):
            exe(self.bin / name, "#!/bin/sh\nexit 0\n")
        exe(self.bin / "node", "#!/bin/sh\n[ \"$1\" = --version ] && echo v22.11.0 || true\n")
        (self.root / "calls.jsonl").write_text("", encoding="utf-8")
        self.env = {"PATH": str(self.bin), "HOME": str(self.home), "LANG": "zh_CN.UTF-8", "USER": "owner"}
        self.inst = self.root / "inst"
        self.work = self.root / "work"
        self.out, self.err = io.StringIO(), io.StringIO()
        self.scaffold_calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def answers(self, **extra):
        d = {
            "language": "zh", "agent": "claude", "im": "feishu",
            "app_id": "cli_test", "app_secret": "feishu-secret-1",
            "instance_dir": str(self.inst), "workdir": str(self.work),
            "name": "测试助手", "owner_name": "主人", "owner_open_id": "ou_owner",
        }
        d.update(extra)
        return d

    def validator(self, channel, creds, context):
        return {"ok": True, "data": {"bot_open_id": "ou_bot", "bot_name": "测试助手"}}

    def scaffold(self, inst, env):
        self.scaffold_calls.append((inst, dict(env)))
        Path(inst, "scaffolded").write_text("yes", encoding="utf-8")
        return 0, "scaffold ok", ""

    def run_wizard(self, answers=None, **kw):
        args = dict(interactive=False, out=self.out, err=self.err, env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
        args.update(kw)
        return S.run(answers if answers is not None else self.answers(), **args)

    def calls(self):
        return [json.loads(x) for x in (self.root / "calls.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    def test_feishu_happy_path_noninteractive(self):
        got = self.run_wizard()
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertEqual(got["steps"], {"language": "done", "agents": "done", "controller": "done", "im": "done", "generate": "done", "health": "done", "next": "done"})
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["language"], cfg["owner_open_id"], cfg["bot_open_id"]), ("zh", "ou_owner", "ou_bot"))
        self.assertEqual(cfg["decide"]["backend"], "rules")
        self.assertEqual((cfg["add_dirs"], cfg["private"]["search_roots"]), ([], []))
        self.assertTrue(cfg["channels"]["feishu"]["enabled"])
        rt = json.loads((self.inst / "state" / "runtime.json").read_text(encoding="utf-8"))
        self.assertEqual(rt["ctrl"], {"agent": "claude"})
        self.assertEqual(len(self.scaffold_calls), 1)
        output = self.out.getvalue() + self.err.getvalue() + json.dumps(self.calls(), ensure_ascii=False)
        self.assertNotIn("feishu-secret-1", output)
        self.assertIn("/projects init", self.out.getvalue())
        self.assertIn("/tasks", self.out.getvalue())
        self.assertIn("/status", self.out.getvalue())
        text = self.out.getvalue() + self.err.getvalue()
        self.assertIn("https://cli.devin.ai/install.sh", text)
        self.assertIn("npm install -g @earendil-works/pi", text)

    def test_setup_output_flushes_every_line(self):
        """stdout 重定向时也逐行冲：say 写完一行立刻 flush，别的写入不会插到它前面。"""
        class Flushy(io.StringIO):
            def __init__(self): super().__init__(); self.flushes = 0
            def flush(self): self.flushes += 1; super().flush()
        out = Flushy()
        wiz = S.Wizard(answers={}, interactive=False, out=out, err=self.err, env=dict(self.env))
        self.addCleanup(wiz.close)
        wiz.say("一行")
        self.assertGreaterEqual(out.flushes, 1)

    def test_answers_file_wider_than_0600_warns_without_blocking(self):
        """--answers 文件权限宽于 0600：stderr 提醒 chmod 600；0600 不提醒。只提醒，不拦安装。"""
        p = self.root / "answers.json"
        p.write_text(json.dumps(self.answers(), ensure_ascii=False), encoding="utf-8")
        for mode, want in ((0o644, True), (0o600, False)):
            with self.subTest(mode=oct(mode)):
                p.chmod(mode)
                err = io.StringIO()
                with mock.patch("sys.stderr", err):
                    S.warn_answers_file_mode(str(p), self.answers())
                self.assertEqual("chmod 600" in err.getvalue(), want)
                if want: self.assertIn("0644", err.getvalue())

    def test_directory_answers_are_written_only_when_given(self):
        """没答 add_dirs/search_roots 时新实例这两处为空；答案显式给了目录才写入（列表与 config.json 同形，字符串兼容逗号分隔），重跑省略答案沿用现值。"""
        self.assertTrue(self.run_wizard()["ok"], self.err.getvalue())
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["add_dirs"], cfg["private"]["search_roots"]), ([], []))

        shutil.rmtree(self.inst)
        got = self.run_wizard(self.answers(add_dirs="~/kb, ~/shared", search_roots="~/kb, ~/references"))
        self.assertTrue(got["ok"], self.err.getvalue())
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["add_dirs"], ["~/kb", "~/shared"])
        self.assertEqual(cfg["private"]["search_roots"], [{"root": "~/kb", "exclude": []}, {"root": "~/references", "exclude": []}])

        again = self.answers()
        self.assertTrue(self.run_wizard(again)["ok"], self.err.getvalue())
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["add_dirs"], ["~/kb", "~/shared"])
        self.assertEqual(cfg["private"]["search_roots"], [{"root": "~/kb", "exclude": []}, {"root": "~/references", "exclude": []}])

        shutil.rmtree(self.inst)
        root = {"root": "~/notes", "exclude": ["**/people/**", "**/drafts/**"]}
        got = self.run_wizard(self.answers(add_dirs=["~/notes", "~/shared"], search_roots=[root]))
        self.assertTrue(got["ok"], self.err.getvalue())
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["add_dirs"], ["~/notes", "~/shared"])
        self.assertEqual(cfg["private"]["search_roots"], [root])

    def test_blank_directory_answers_are_treated_as_not_given_on_rerun(self):
        """add_dirs/search_roots 写成空串或纯空白时按没给处理：老实例重跑沿用现值，不清空。"""
        root = {"root": "~/notes", "exclude": ["**/people/**"]}
        got = self.run_wizard(self.answers(add_dirs=["~/notes"], search_roots=[root]))
        self.assertTrue(got["ok"], self.err.getvalue())
        path = self.inst / "config.json"
        for blank in ("", " \t\n  "):
            with self.subTest(blank=repr(blank)):
                got = self.run_wizard(self.answers(add_dirs=blank, search_roots=blank))
                self.assertTrue(got["ok"], self.err.getvalue())
                cfg = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(cfg["add_dirs"], ["~/notes"])
                self.assertEqual(cfg["private"]["search_roots"], [root])

    def test_config_shape_directory_lists_are_not_retry_candidates(self):
        """add_dirs/search_roots 的列表是配置值本身：原样取出、显式空列表能清空，也不再被当成失败后重试的下一组答案。"""
        root = {"root": "~/notes", "exclude": ["**/people/**"]}
        book = S.AnswerBook({"add_dirs": ["~/notes", "~/shared"], "search_roots": [root]})
        self.assertEqual(book.get("add_dirs", "generate"), ["~/notes", "~/shared"])
        self.assertEqual(book.get("search_roots", "generate"), [root])
        self.assertFalse(book.can_retry("generate"))
        self.assertTrue(S.AnswerBook({"name": ["甲", "乙"]}).can_retry("generate"))

        empty = S.AnswerBook({"add_dirs": [], "search_roots": []})
        self.assertEqual(empty.get("add_dirs", "generate", S.MISSING), [])
        self.assertEqual(empty.get("search_roots", "generate", S.MISSING), [])

    def test_existing_decide_backend_is_preserved_on_rerun(self):
        """老实例已经写了 decide.backend：重跑安装向导只更新向导管的字段，不把它换回缺省。"""
        self.assertTrue(self.run_wizard()["ok"], self.err.getvalue())
        path = self.inst / "config.json"
        cfg = json.loads(path.read_text(encoding="utf-8"))
        cfg["decide"]["backend"] = "jev"
        cfg["decide"]["key_file"] = "~/jev-key"
        path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(self.run_wizard()["ok"], self.err.getvalue())
        cfg = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((cfg["decide"]["backend"], cfg["decide"]["key_file"]), ("jev", "~/jev-key"))


    def test_real_scaffold_is_called_for_feishu_instance(self):
        got = self.run_wizard(scaffold_runner=None)
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertTrue((self.inst / "yonty-bot.json").exists())
        self.assertTrue((self.inst / "current").is_symlink())
        self.assertTrue((self.inst / "bridge.py").exists() or (self.inst / "current" / "bridge.py").exists())
        self.assertTrue((self.inst / "state" / "runtime.json").exists())
        releases = lambda: sorted(p.name for p in (self.inst / "releases").iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith("."))
        before = releases()
        (self.inst / "state" / "heartbeat").write_text(str(time.time()), encoding="utf-8")
        self.out, self.err = io.StringIO(), io.StringIO()
        got = self.run_wizard(scaffold_runner=None)
        self.assertTrue(got["ok"], self.err.getvalue())
        # 同一提交同一内容重跑也建新 release（上一版留着回滚），current 换到新的；服务在跑时提示重启
        self.assertEqual(releases(), before + [os.path.basename(os.readlink(self.inst / "current"))])
        self.assertNotEqual(os.path.basename(os.readlink(self.inst / "current")), before[-1])
        self.assertIn("重启服务后这次生成的代码和配置才生效", self.out.getvalue())

    def test_old_releases_are_cleaned_after_generate(self):
        """装完后清旧 release：scaffold 建成的只留最近 5 个；current 指着的和回滚要用的那个（这次之前 current 指的）永远不删；
        不是 scaffold 建成的条目不碰。删不掉不影响生成结果，只在输出里说一句。"""
        self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())
        first = os.path.basename(os.readlink(self.inst / "current"))
        names = lambda: sorted(os.listdir(self.inst / "releases"))
        plant = lambda nos: [(self.inst / "releases" / f"{n:04d}-000000{n}").mkdir() for n in nos]   # 冒充旧 release，排在第一版和这次要建的之间
        plant(range(2, 9))
        other = self.inst / "releases" / ".0000-cafebabe.4242"; other.mkdir()   # scaffold 没做完的半成品：不归这一步清
        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())
        new = os.path.basename(os.readlink(self.inst / "current"))
        self.assertEqual(names(), [".0000-cafebabe.4242", first] + [f"{n:04d}-000000{n}" for n in range(5, 9)] + [new], "只留最近 5 个，外加回滚要用的第一版")
        self.assertNotIn("没清掉", self.err.getvalue())
        # 再跑一次回滚要用的是上一版的 current；删不掉（0006 那个删不了）：生成照样算成功，别的照删，说一句点名它
        plant(range(10, 13))
        real, refused = S.fsio.rmdir_under, self.inst / "releases" / "0006-0000006"
        self.out, self.err = io.StringIO(), io.StringIO()
        with mock.patch.object(S.fsio, "rmdir_under", lambda target, root, why="": False if os.path.basename(target) == refused.name else real(target, root, why)):
            self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())
        self.assertEqual(names(), [".0000-cafebabe.4242", refused.name, new] + [f"{n:04d}-000000{n}" for n in range(10, 13)] + [os.path.basename(os.readlink(self.inst / "current"))])
        self.assertIn("旧 release 没清掉", self.err.getvalue()); self.assertIn(str(refused), self.err.getvalue())
        self.assertNotIn("没清掉", self.out.getvalue())

    def test_wizard_preserves_plain_platforms_directory_and_says_where_it_went(self):
        """实例里主人自己放的 platforms/ 普通目录，向导重跑生成时不许丢：scaffold 在暂存里挪开，换入后还在，向导输出说清挪到了哪。"""
        (self.inst / "platforms").mkdir(parents=True)
        (self.inst / "platforms" / "keep.txt").write_text("主人自己的文件\n", encoding="utf-8")
        got = self.run_wizard(scaffold_runner=None)
        self.assertTrue(got["ok"], self.err.getvalue())
        backups = list(self.inst.glob("platforms.before-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "keep.txt").read_text(encoding="utf-8"), "主人自己的文件\n")
        self.assertEqual(os.readlink(self.inst / "platforms"), "current/platforms")
        self.assertIn(str(backups[0]), self.out.getvalue())
        self.assertIn("内容没有删", self.out.getvalue())

    def test_unusable_agent_is_rejected_and_login_is_not_started(self):
        (self.root / "claude.loggedin").unlink()
        got = self.run_wizard()
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "agents")
        self.assertIn("claude auth login", self.err.getvalue() + self.out.getvalue())
        self.assertFalse((self.inst / "config.json").exists())
        self.assertFalse(self.inst.exists(), "Ctrl-C 时连空目录也不留下")
        self.assertFalse(any(c["cmd"] == "claude" and c["args"][:2] == ["auth", "login"] for c in self.calls()))


    def test_discovered_agy_can_be_controller_and_runtime_carries_model(self):
        exe(self.bin / "agy", "#!/bin/sh\nif [ \"$1\" = models ]; then printf 'gemini-free\tGemini Free\n'; exit 0; fi\nexit 1\n")
        answers = self.answers(agent="agy")
        got = self.run_wizard(answers)
        self.assertTrue(got["ok"], self.err.getvalue())
        rt = json.loads((self.inst / "state" / "runtime.json").read_text(encoding="utf-8"))
        self.assertEqual(rt["ctrl"], {"agent": "agy", "model": "gemini-free"})
        row = next(x for x in got["agents"] if x["name"] == "agy")
        self.assertTrue(row["usable"], row)
        cat = json.loads((self.inst / "state" / "agents-models.json").read_text(encoding="utf-8"))
        self.assertEqual(cat["defaults"]["agy"]["model"], "gemini-free")
        self.assertTrue(cat["agents"]["agy"]["ok"])



    def test_language_default_follows_injected_locale(self):
        answers = self.answers()
        answers.pop("language", None)
        env = dict(self.env, LANG="en_US.UTF-8")
        got = self.run_wizard(answers, env=env)
        self.assertEqual(got["language"], "en")
        self.assertIn("Setup wizard complete.", self.out.getvalue())

    def test_agy_login_failure_lists_command_without_running_it(self):
        exe(self.bin / "agy", "#!/bin/sh\nif [ \"$1\" = models ]; then echo 'Not logged in. Run agy auth login' >&2; exit 1; fi\nif [ \"$1\" = auth ] && [ \"$2\" = login ]; then echo login-started >> \"$0.login-ran\"; exit 99; fi\nexit 1\n")
        answers = self.answers(agent="claude")
        got = self.run_wizard(answers)
        self.assertTrue(got["ok"], self.err.getvalue())   # Claude 仍可用；agy 只是列成没登录
        text = self.out.getvalue() + self.err.getvalue()
        self.assertIn("agy auth login", text)
        self.assertFalse((self.bin / "agy.login-ran").exists())

    def test_im_failure_retries_only_im_step(self):
        count = {"n": 0}
        def flaky(channel, creds, context):
            count["n"] += 1
            return {"ok": count["n"] > 1, "message": "bad secret bad-secret next feishu-secret-2", "data": {"bot_open_id": "ou_bot"}}
        answers = self.answers(app_secret=["bad-secret", "feishu-secret-2"])
        got = self.run_wizard(answers, im_validator=flaky)
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertEqual(count["n"], 2)
        self.assertEqual(len(self.scaffold_calls), 1)
        self.assertIn("******", self.err.getvalue())
        self.assertNotIn("bad-secret", self.err.getvalue() + self.out.getvalue())
        self.assertNotIn("feishu-secret-2", self.err.getvalue() + self.out.getvalue(), "还没轮到的重试 secret 也属于已知秘密，报错带出时必须整串遮住")

    def test_scaffold_failure_rolls_back_half_instance(self):
        def bad_scaffold(inst, env):
            Path(inst, "releases").mkdir(exist_ok=True)
            Path(inst, "half").write_text("x", encoding="utf-8")
            return 1, "", "boom"
        got = self.run_wizard(scaffold_runner=bad_scaffold)
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "generate")
        self.assertFalse((self.inst / "releases").exists())
        self.assertFalse((self.inst / "half").exists())
        self.assertFalse((self.inst / "yonty-bot.json").exists())
        self.assertFalse(self.inst.exists(), "新实例生成失败时连空目录也不留下")

    def test_generate_failing_before_staging_leaves_the_existing_instance_byte_identical(self):
        """已有实例上重跑，工作目录建不出来（上级是个文件）：实例和生成前逐字节一样，连 keep.txt 都在，实例旁边不留暂存目录。
        （以前这一步排在快照之前，按空快照把整个实例清空。）"""
        self.assertTrue(self.run_wizard(self.answers())["ok"], self.err.getvalue())
        keep = self.inst / "keep.txt"
        keep.write_text("keep", encoding="utf-8")
        before = tree(self.inst)
        blocker = self.root / "blocker"
        blocker.write_text("file", encoding="utf-8")
        got = self.run_wizard(self.answers(workdir=str(blocker / "sub"), name="改名后"))
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "generate")
        self.assertIn("目录建不出来", self.err.getvalue())
        self.assertEqual(tree(self.inst), before, "生成没成，已有实例却变了")
        self.assertTrue(keep.exists())
        self.assertEqual([x for x in os.listdir(self.root) if "yb-setup" in x], [], "实例旁边留下了暂存目录")

    def test_real_scaffold_failing_halfway_leaves_the_existing_instance_byte_identical(self):
        """已有实例上重跑，真的 scaffold 写到服务文件时失败（那里被换成了目录）：之前它已经改过 claude-settings.json、current、生成记录。
        实例必须和生成前逐字节一样（设置文件里的哨兵原样在，current 还指着原来那一版），不吐调用栈。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        svc = self.inst / ("fcb-" + self.inst.name + ".service")
        settings = self.inst / "claude-settings.json"
        sentinel = '{"sentinel":"old-settings"}\n'
        settings.write_text(sentinel, encoding="utf-8")
        self.assertTrue(svc.is_file(), "第一次生成后服务文件该是普通文件")
        svc.unlink()
        svc.mkdir()
        before = tree(self.inst)
        got = self.run_wizard(self.answers(name="改名后"), scaffold_runner=None)
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "generate")
        self.assertIn("IsADirectoryError", self.err.getvalue(), "原因照旧是 scaffold 自己报的那一句")
        self.assertEqual(tree(self.inst), before, "scaffold 半路失败，已有实例的文件被换了")
        self.assertEqual(settings.read_text(encoding="utf-8"), sentinel)
        self.assertEqual([x for x in os.listdir(self.root) if "yb-setup" in x], [], "实例旁边留下了暂存目录")

    def test_generate_failing_on_an_empty_config_leaves_it_byte_identical(self):
        """已有实例的 config.json 是空的 {}（scaffold 不要的形状）：生成失败后它还是原来那几个字节，别的文件也不多。"""
        self.inst.mkdir()
        (self.inst / "config.json").write_bytes(b"{}\n")
        def bad_scaffold(inst, env): return 1, "", "boom"
        got = self.run_wizard(self.answers(), scaffold_runner=bad_scaffold)
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "generate")
        self.assertEqual((self.inst / "config.json").read_bytes(), b"{}\n", "空配置被整份新配置顶掉了")
        self.assertEqual(sorted(os.listdir(self.inst)), ["config.json"])

    def test_commit_failing_halfway_restores_each_replaced_file_from_its_backup(self):
        """换进实例的中途失败（比如磁盘满）：已经换掉的按备份逐个还原，这次新放进来的拿掉，实例和生成前逐字节一样；
        每个失败的位置都试一遍。已有实例上改名重跑，真的 scaffold 成功，换到第 k 份时 rename 报错。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        for k in range(1, 9):
            with self.subTest(fail_at=k):
                before = tree(self.inst, touched=False)
                real, moves = os.rename, []
                def no_space(src, dst):
                    moves.append(dst)
                    if len(moves) == k: raise OSError(errno.ENOSPC, "No space left on device", dst)
                    return real(src, dst)
                with mock.patch.object(S.os, "rename", no_space):
                    got = self.run_wizard(self.answers(name=f"改名后{k}"), scaffold_runner=None)
                if got["ok"]: break        # 换入只有不到 k 步：后面的位置不存在
                self.assertFalse(got["ok"])
                self.assertEqual(got["failed_step"], "generate")
                # 报错之后不许接着往下换：多出来的 rename 只能是把备份换回已经换过的那几条（回滚只用 rename，不复制）
                self.assertGreaterEqual(len(moves), k)
                self.assertTrue(set(moves[k:]) <= set(moves[:k - 1]), f"报错之后还换了别的：{moves[k:]}")
                self.assertIn("换进实例时没换成", self.err.getvalue())
                self.assertIn("还原成生成前的样子", self.err.getvalue())
                self.assertNotIn("Traceback", self.err.getvalue())
                self.assertEqual(tree(self.inst, touched=False), before, f"第 {k} 步失败后实例没回到生成前的样子")
                self.assertEqual([x for x in os.listdir(self.root) if "yb-setup" in x], [], "还原成功后不该留下暂存目录")
        self.assertGreater(k, 1, "换入至少该有两步，不然这个测试什么都没试到")

    def quiet(self):
        self.out.seek(0); self.out.truncate(0); self.err.seek(0); self.err.truncate(0)

    def holders(self, name="inst"):
        return [x for x in os.listdir(self.root) if x.startswith(f".{name}.yb-setup-")]

    # 软链：向导不处理。外来软链逐个形状跑向导，只许“开工前拒”；scaffold 自建的链接照常完成。复审第十轮的三个复现都在表里：
    # code-outside（bridge.py → 实例外的重要文件：以前 rc=0 说完成，原文件的字节丢了、bridge.py 变断链）、
    # config-alias-service（config.json → fcb-inst.service：以前 rc=0，读出来的配置是服务文件）、
    # rules-current（rules.md → current/rules-target.md：以前按 current/ 前缀豁免，软链被普通文件顶掉）；config-current 也在。
    def test_foreign_symlinks_are_refused_before_touching_anything(self):
        """实例里有 scaffold 没建的软链，逐个形状跑向导，只许一种结果——开工前拒：generate 这一步没过（命令行 rc 非 0），
        逐条说清哪个文件、指向哪里、换成普通文件后重跑；整个实例和实例旁边的文件树逐字节（连 inode、时间）不变，实例外的目标文件不变，
        不建工作目录、不留暂存目录、不跑 scaffold。
        表里：config.json 指向普通文件（绝对/相对、实例里/实例外、套 2 层）、指向目录（绝对/相对，含 ../../escape-target 和它旁边那份无关 JSON）、
        目标不在（绝对/相对）、转圈、指向管道、指向服务文件、指向 current/ 下的文件；守则（实例外的、current/ 下的）；prompts 里的文件，
        prompts、actions 目录自己，roles 里的文件和它的子目录；凭据文件；state 里的 runtime.json、agents-models.json、projects.json，顶层 state 自己
        （指向目录或文件）；scaffold 管的代码名指向实例外、current/ 下别的名字、写成绝对路径，hooks 指向实例外；current 指向实例外、别的目录、
        带 .. 的路径；releases 自己、logs 里的文件。
        第十三轮的两处复现也在表里：企微凭据写到实例外的绝对路径、它的父目录（或再往上一级）是软链（以前实例外的路径预检直接跳过，
        换入之后写凭据时才拒，config、current 已经换了）；相对路径里软链后面的 ..（state/credlink/../wecom-credentials.json：
        以前 .. 先被化简掉，漏了那级软链，向导照样跑完）；releases/ 里不是 scaffold 起的条目（.0009-attacker、多出来的文件和目录、名字像 release
        却是普通文件；以前点开头的整类跳过、普通文件不查）。第十四轮：凭据路径带 .. 或 .（实例外的 missing/../credlink/x.json：以前预检在 missing 处停扫，
        漏了化简后的软链父目录，换入之后写凭据才拒，config、current 已经换了；现在一律开工前拒）。"""
        case = self.root / "case"; case.mkdir()
        self.inst, self.work = case / "inst", case / "work"
        self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())     # 真 scaffold：实例里有它自己建的那套链接
        base = self.root / "base"; shutil.copytree(self.inst, base, symlinks=True)
        cfg, rules, text = self.inst / "config.json", self.inst / "rules.md", (base / "config.json").read_text(encoding="utf-8")
        cur = self.inst / "current"       # current 指向的目录：scaffold 建的 release
        shared, outside = self.root / "shared", self.root / "outside"; shared.mkdir()
        decoy, real_dir, other = case / "escape-target", self.root / "escape-target", self.root / "elsewhere"

        def put(path, body, mode=None):
            path.parent.mkdir(parents=True, exist_ok=True); path.write_text(body, encoding="utf-8")
            if mode is not None: os.chmod(path, mode)
            return path
        def raw(p, target):
            """p 链到 target（原样写进链接）。"""
            if p.is_symlink() or p.is_file(): p.unlink()
            elif p.exists(): shutil.rmtree(p)
            p.parent.mkdir(parents=True, exist_ok=True); os.symlink(target, p)
        def link(p, real, absolute=True): raw(p, str(real) if absolute else os.path.relpath(real, p.parent))
        def chain(p, real, n):
            """p 起 n 层软链到 real（n-1 个中间链接）。"""
            for i in range(n - 1, 0, -1): link(put(p.parent / f"mid{i}.json", ""), p.parent / f"mid{i - 1}.json" if i > 1 else real)
            link(p, p.parent / f"mid{n - 1}.json")
        def foreign_links():
            """实例里不是 scaffold 建成样子的软链：路径 → 指向（不跟着走）。releases/ 里只认 scaffold 自己建的那种钩子链接
            （hooks/git、hooks/git-owner 指向本 release 里的 fcb-forward、fcb-githook）：release 条目自己是软链、钩子改指别处、别处多出来的链接都算。"""
            out = {}
            for d, dirs, files in os.walk(self.inst, followlinks=False):
                if d == str(self.inst): dirs[:] = [x for x in dirs if not (x == "releases" and not os.path.islink(os.path.join(d, x)))]
                for n in dirs + files:
                    p = os.path.join(d, n)
                    if os.path.islink(p) and not (d == str(self.inst) and S.Wizard.scaffold_link(S.Wizard, n, p)): out[p] = os.readlink(p)
            rel = self.inst / "releases"
            for r in (sorted(rel.iterdir()) if rel.is_dir() and not rel.is_symlink() else []):
                if r.name.startswith("."): continue
                if r.is_symlink(): out[str(r)] = os.readlink(r)
                else: out.update(S.Wizard.release_links(S.Wizard, str(r)))
            return out
        def outside_state():
            """实例外要盯的每一个文件：正文、权限（软链是指向）。"""
            out = {}
            for d in (shared, outside, other, real_dir):
                for x in ([d] if d.is_file() else sorted(d.rglob("*")) if d.exists() else []):
                    out[x] = os.readlink(x) if x.is_symlink() else (x.read_bytes(), stat.S_IMODE(x.stat().st_mode)) if x.is_file() else None
            return out
        def out_real(absolute): real = put(shared / "real-config.json", text); link(cfg, real, absolute); return real
        def directory_rel():
            put(real_dir / "marker.txt", "marker\n"); put(decoy, '{\n  "keep": "sentinel"\n}\n'); link(cfg, real_dir, False)
        def loop(): link(put(self.inst / "b.json", ""), cfg); link(cfg, self.inst / "b.json")
        def fifo(): f = self.inst / "pipe"; os.mkfifo(f); link(cfg, f)
        def state_link(to_dir=True):
            shutil.move(self.inst / "state", other / "state")       # state 挪到实例外，原位置留软链：指向目录，或者指向一个普通文件
            link(self.inst / "state", other / "state" if to_dir else put(self.inst / "state-file.txt", "x"))

        def set_wecom_credentials(relpath):
            """config.json 里企微的自定义凭据路径（相对实例目录）。"""
            c = json.loads(cfg.read_text(encoding="utf-8")); c.setdefault("channels", {}).setdefault("wecom", {})["credentials"] = relpath
            cfg.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        def hardlink(p, target, mode=0o644):
            """p 和实例外的 target 是同一个 inode，权限带 group/other 位：以前向导会把它 chmod 0600。"""
            os.link(p, target); os.chmod(target, mode)
        def outside_credentials(levels=1):
            """企微凭据写到实例外的绝对路径：从凭据文件往上第 levels 级上级是软链（指向实例外的真目录），其余上级都是普通目录。"""
            real, alias = other / "cred-real", other / "cred-alias"
            (real / "sub" if levels > 1 else real).mkdir(parents=True)
            os.symlink(real, alias)
            set_wecom_credentials(str(alias.joinpath(*["sub"] * (levels - 1), "wecom-credentials.json")))
            return alias, real
        def old_release():
            """current 没指向的那个 release（跑过两次才有）。"""
            return next(p for p in (self.inst / "releases").iterdir() if p.is_dir() and not p.is_symlink() and p.name != os.path.basename(os.readlink(self.inst / "current")))
        cred_dir, real_cur = other / "cred-dir", (lambda: Path(os.path.realpath(cur)))   # current 真正指向的 release 目录
        rows = [
            ("config-abs-in", lambda: link(cfg, put(self.inst / "conf" / "real.json", text))),
            ("config-rel-in", lambda: link(cfg, put(self.inst / "conf" / "real.json", text), False)),
            ("config-abs-out", lambda: out_real(True)), ("config-rel-out", lambda: out_real(False)),
            ("config-chain-2", lambda: chain(cfg, put(self.inst / "real.json", text), 2)),
            ("config-directory-abs", lambda: link(cfg, shared)), ("config-directory-rel", directory_rel),
            ("config-dangling-abs", lambda: link(cfg, other / "config.json")), ("config-dangling-rel", lambda: link(cfg, other / "config.json", False)),
            ("config-loop", loop), ("config-fifo", fifo),
            ("config-alias-service", lambda: raw(cfg, "fcb-inst.service")),
            ("config-current", lambda: link(cfg, put(cur / "config-real.json", text))),
            ("rules-outside", lambda: link(rules, put(outside / "rules-real.md", "# x\n"))),
            ("rules-current", lambda: link(rules, put(cur / "rules-target.md", ""))),
            ("prompts-file", lambda: link(self.inst / "prompts" / "a.md", put(self.inst / "real.md", "# 守则\n"), False)),
            ("prompts-dir", lambda: link(self.inst / "prompts", put(other / "prompts-real" / "a.md", "# x\n").parent)),
            ("actions-dir", lambda: link(self.inst / "actions", other / "actions-real")),
            ("roles-file", lambda: link(self.inst / "roles" / "extra.md", put(outside / "role-real.md", "# x\n"))),
            ("roles-subdir", lambda: link(self.inst / "roles" / "sub", other / "roles-sub")),
            ("credentials", lambda: link(self.inst / "state" / "feishu-credentials.json", put(self.inst / "creds-real.json", "{}\n"), False)),
            ("state-runtime", lambda: link(self.inst / "state" / "runtime.json", put(self.inst / "runtime-real.json", "{}\n"), False)),
            ("state-agents-models", lambda: link(self.inst / "state" / "agents-models.json", put(self.inst / "cat-real.json", "{}\n"), False)),
            ("state-projects", lambda: link(self.inst / "state" / "projects.json", put(self.inst / "projects-real.json", "{}\n"), False)),
            ("state-link", state_link), ("state-to-file", lambda: state_link(False)),
            ("code-outside", lambda: link(self.inst / "bridge.py", put(outside / "important.py", "important\n"))),
            ("code-wrong-name", lambda: raw(self.inst / "bridge.py", "current/tasks.py")),
            ("code-absolute", lambda: link(self.inst / "bridge.py", cur / "bridge.py")),
            ("hooks-outside", lambda: link(self.inst / "hooks", other / "hooks-real")),
            ("current-outside", lambda: link(self.inst / "current", other / "code")),
            ("current-elsewhere", lambda: raw(self.inst / "current", "code")),
            ("current-dotdot", lambda: raw(self.inst / "current", "releases/../releases/0001-x")),
            ("releases-link", lambda: (shutil.rmtree(self.inst / "releases"), link(self.inst / "releases", other / "releases-real"))),
            ("logs-file", lambda: link(self.inst / "logs" / "bridge.log", put(outside / "log-real.txt", "x\n"))),
            # 第十一轮（写入层封死之前的三个复现）：凭据路径的父目录是软链（以前只看叶子，secret 写进了实例外的目录）、
            # release 里的钩子链接被改指实例外、release 条目自己、release 里的代码被换成链接、多出来的链接（以前 releases/ 整个跳过）、
            # 凭据文件有硬链接（以前内容没变也 chmod 0600，实例外同一个 inode 的权限跟着变）
            ("credential-parent-link", lambda: (set_wecom_credentials("state/credlink/wecom-credentials.json"), cred_dir.mkdir(parents=True), link(self.inst / "state" / "credlink", cred_dir))),
            # 软链后面的 ..：物理上落到它指向的那个目录的上一级，按化简后的路径看就漏了这级软链
            ("credential-parent-link-dotdot", lambda: (set_wecom_credentials("state/credlink/../wecom-credentials.json"), cred_dir.mkdir(parents=True), link(self.inst / "state" / "credlink", cred_dir))),
            ("credential-outside-parent-link", lambda: outside_credentials(1)),
            ("credential-outside-grandparent-link", lambda: outside_credentials(2)),
            ("credentials-hardlink", lambda: hardlink(self.inst / "state" / "feishu-credentials.json", outside / "hard-target.json")),
            ("release-hook-outside", lambda: raw(real_cur() / "hooks" / "git" / "pre-push", str(put(outside / "victim-hook", "#!/bin/sh\n")))),
            ("release-hook-outside-old", lambda: (self.assertTrue(self.run_wizard(self.answers(name="再跑一次"), scaffold_runner=None)["ok"]), shutil.rmtree(self.work, ignore_errors=True), old_release(),
                                                  raw(old_release() / "hooks" / "git" / "pre-push", str(put(outside / "victim-hook", "#!/bin/sh\n"))))),
            ("release-hook-other-release", lambda: raw(real_cur() / "hooks" / "git-owner" / "pre-push", "../../0009-zzz/hooks/git/fcb-githook")),
            ("release-entry-link", lambda: (shutil.rmtree(old_dir := next(p for p in (self.inst / "releases").iterdir() if p.is_dir() and not p.is_symlink())), link(old_dir, other / "release-real"))),
            ("release-code-link", lambda: raw(real_cur() / "bridge.py", str(put(outside / "important.py", "important\n")))),
            ("release-extra-link", lambda: link(real_cur() / "extra-link", other / "x")),
            # 第十三轮：releases/ 里不是 scaffold 建的条目（以前点开头的整类跳过，普通文件、不点开头的目录不查）
            ("release-dot-entry", lambda: put(self.inst / "releases" / ".0009-attacker", "x\n")),
            ("release-stray-dir", lambda: (self.inst / "releases" / "notes").mkdir()),
            ("release-stray-file", lambda: put(self.inst / "releases" / "notes.txt", "x\n")),
            ("release-file-named-like-release", lambda: put(self.inst / "releases" / "0009-cafebabe123", "x\n")),
            # 第十四轮：凭据路径带 .. 或 .（以前 missing/../credlink/x.json 预检在 missing 处停扫，漏了化简后的软链父目录，换入之后写凭据才拒）。
            # 实例外的绝对写法（前面一段不在、再上一级是软链；路上没有软链）、带 . 的，实例里的相对写法：都开工前拒
            ("credential-outside-dotdot-missing", lambda: ((other / "cred-real").mkdir(parents=True), os.symlink(other / "cred-real", other / "credlink"),
                                                           set_wecom_credentials(str(other / "missing" / ".." / "credlink" / "wecom-credentials.json")))),
            ("credential-outside-dotdot-plain", lambda: ((other / "cred-real").mkdir(parents=True), set_wecom_credentials(str(other / "cred-real" / ".." / "cred-real" / "wecom-credentials.json")))),
            ("credential-outside-dot", lambda: ((other / "cred-real").mkdir(parents=True), set_wecom_credentials(str(other / "cred-real") + "/./wecom-credentials.json"))),   # 字符串拼：pathlib 的 / 会吞掉 . 段
            ("credential-in-dotdot", lambda: ((self.inst / "state" / "credlink").mkdir(), set_wecom_credentials("state/credlink/../wecom-credentials.json"))),
            ("credential-in-dot", lambda: set_wecom_credentials("state/./wecom-credentials.json")),
        ]
        hard_rows = {"credentials-hardlink"}   # 这几行放进的不是软链：硬链接的凭据；实例外凭据路径的上级软链（链接在实例外，foreign_links 看不见）；releases/ 里多出来的条目
        outside_rows, entry_rows = {"credential-outside-parent-link", "credential-outside-grandparent-link"}, {"release-dot-entry", "release-stray-dir", "release-stray-file", "release-file-named-like-release"}
        # 只因凭据路径带 .. 或 . 就拒的几行（路上没有软链、没有硬链接）：→ 预检点名的那一段；dotted 是预检点名的整条路径（相对写法按实例目录拼出来的那个字面）
        dot_rows = {"credential-outside-dotdot-missing": "..", "credential-outside-dotdot-plain": "..", "credential-outside-dot": ".", "credential-in-dotdot": "..", "credential-in-dot": "."}
        dotted = {"credential-outside-dotdot-missing": other / "missing" / ".." / "credlink" / "wecom-credentials.json",
                  "credential-outside-dotdot-plain": other / "cred-real" / ".." / "cred-real" / "wecom-credentials.json",
                  "credential-outside-dot": str(other / "cred-real") + "/./wecom-credentials.json",   # 用字符串拼、不套 Path：pathlib 会吞掉 . 段
                  "credential-in-dotdot": self.inst / "state" / "credlink" / ".." / "wecom-credentials.json",
                  "credential-in-dot": str(self.inst / "state") + "/./wecom-credentials.json"}
        dir_rows = {"credential-parent-link", "credential-parent-link-dotdot"} | outside_rows   # 该说“换成普通目录”的：卡住的那一级是目录
        wecom_rows = {"credential-parent-link", "credential-parent-link-dotdot"} | outside_rows | set(dot_rows)   # 企微的自定义凭据路径
        wecom_answers = {"im": "wecom", "owner_userid": "owner1", "bot_id": "bot-1", "bot_secret": "wecom-secret-1"}
        for name, make in rows:
            for d in (self.inst, real_dir, other, self.work):
                if d.is_symlink() or d.exists(): shutil.rmtree(d)
            for f in sorted(shared.rglob("*"), reverse=True):
                if f.is_file(): f.unlink()
            shutil.copytree(base, self.inst, symlinks=True)
            make()
            planted, before, before_out = foreign_links(), tree(case), outside_state()
            self.assertTrue(planted or name in hard_rows | outside_rows | entry_rows | dot_rows.keys(), "这一行没放进外来软链")
            self.scaffold_calls.clear(); self.quiet()
            got = self.run_wizard(self.answers(name="新名字", **(wecom_answers if name in wecom_rows else {})))
            err = self.err.getvalue()
            with self.subTest(shape=name):
                self.assertNotIn("Traceback", self.out.getvalue() + err)
                self.assertFalse(got["ok"], (self.out.getvalue() + err)[-1500:])
                self.assertEqual(got["failed_step"], "generate")
                self.assertEqual(tree(case), before, "开工前拒绝，实例和它旁边的文件树却变了")
                self.assertEqual(outside_state(), before_out, "开工前拒绝，实例外的文件却变了")
                self.assertFalse(self.work.exists(), "被拒了却建了工作目录")
                self.assertEqual(self.scaffold_calls, [], "被拒了却跑了 scaffold")
                self.assertEqual([x for x in os.listdir(case) if "yb-setup" in x], [], "留下了暂存目录")
                self.assertIn("没有开始生成，实例没有改动", err)
                for p, t in planted.items(): self.assertIn(f"{p} → {t}", err)
                if name in entry_rows:
                    stray = [p for p in (self.inst / "releases").iterdir() if p.name not in {x.name for x in (base / "releases").iterdir()}]
                    self.assertEqual(len(stray), 1, "这一行没在 releases/ 里放进条目")
                    self.assertIn(f"{stray[0]}：", err); self.assertIn("挪出 releases/ 后重跑", err); self.assertNotIn("怎么办：把上面每一条换成普通文件", err)
                elif name in dot_rows:   # 只因凭据路径带 .. 或 . 就拒（路上没有软链、没有硬链接）：点名整条路径和那一段，实例外什么都没写
                    self.assertIn(f"{dotted[name]}：凭据路径不能带 .. 或 .（有一段是 {dot_rows[name]}）", err)
                    self.assertNotIn("换成普通", err)
                    for d in (other, real_dir):
                        self.assertEqual([p for p in d.rglob("*") if p.is_file()] if d.exists() else [], [])
                else:
                    self.assertIn("换成普通目录后重跑" if name in dir_rows else "换成普通文件后重跑", err)
                    if name in outside_rows:   # 点名实例外那一级（从 / 一路看过来的那一条），实例外的真目录里什么都没写
                        alias = other / "cred-alias"; self.assertIn(f"{alias} → {other / 'cred-real'}（", err)
                        self.assertEqual([p for p in (other / "cred-real").rglob("*") if p.is_file()], [])
                if name == "credential-parent-link-dotdot":   # 软链后面的 ..：软链照旧点名，.. 本身也拒
                    self.assertIn("凭据路径不能带 .. 或 .（有一段是 ..）", err)
                if name == "config-directory-rel":   # 无关的那份 JSON 还是 sentinel
                    self.assertEqual(json.loads(decoy.read_text(encoding="utf-8")), {"keep": "sentinel"})
                if name == "credentials-hardlink":   # 点名这个文件有硬链接；实例外那份的权限还是 0644（outside_state 比过了）
                    self.assertIn(str(self.inst / "state" / "feishu-credentials.json"), err); self.assertIn("硬链接", err)
                if name == "credential-parent-link": self.assertEqual(os.listdir(cred_dir), [], "secret 写进了实例外的目录")

    def test_links_where_the_wizard_never_reads_or_writes_do_not_stop_it(self):
        """向导不读也不写的地方有软链接不影响安装（复审第十三轮：文档写成“外来软链都算”，其实这些地方不查）：
        state/ 里向导不碰的条目、_tmp/、node_modules/、chat-ws/ 里的软链接原样留着、照到的实例外文件不变，真 scaffold 照常完成；
        releases/ 里 scaffold 自己没做完的半成品（.<序号>-<提交>.<进程号>）名字合规矩，也照常。
        对照：这几个目录自己是软链接，还是开工前拒、实例不动。"""
        case = self.root / "case"; case.mkdir()
        self.inst, self.work = case / "inst", case / "work"
        self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())
        victim = self.root / "victim"; victim.write_text("VICTIM\n", encoding="utf-8")
        kept = [self.inst / d / "unrelated-link" for d in ("state", "_tmp", "node_modules", "chat-ws")]
        for p in kept:
            p.parent.mkdir(exist_ok=True); os.symlink(victim, p)
        half = self.inst / "releases" / ".0009-cafebabe123.4242"; half.mkdir()   # scaffold 的 build_release 没做完留下的形状
        self.quiet()
        got = self.run_wizard(self.answers(name="再跑一次"), scaffold_runner=None)
        self.assertTrue(got["ok"], self.out.getvalue() + self.err.getvalue())
        for p in kept: self.assertTrue(p.is_symlink() and os.readlink(p) == str(victim), f"{p} 这条软链接被动了")
        self.assertTrue(half.is_dir(), "没做完的半成品被动了")
        self.assertEqual(victim.read_text(encoding="utf-8"), "VICTIM\n")
        shutil.rmtree(self.inst / "_tmp"); os.symlink(victim, self.inst / "_tmp")   # 对照：目录自己是软链接
        before = tree(case); self.quiet()
        got = self.run_wizard(self.answers(name="再跑两次"), scaffold_runner=None)
        self.assertFalse(got["ok"]); self.assertEqual(got["failed_step"], "generate")
        self.assertEqual(tree(case), before, "开工前拒绝，实例却变了")
        self.assertIn(f"{self.inst / '_tmp'} → {victim}", self.err.getvalue())

    def test_credential_path_with_dot_or_dotdot_is_refused_before_touching_anything(self):
        """凭据路径带 .. 或 .：开工前拒、实例一个字节不动（复审第十四轮的复现：企微凭据写到实例外的绝对路径
        <目录>/missing/../credlink/wecom-credentials.json，missing 不存在、credlink 是软链——写入层先把 .. 化简，预检却在 missing 处停扫，
        漏了化简后的软链父目录，换入之后写凭据才拒，rc=1 而 config、current 已经换了）。
        裁定：凭据路径必须是绝对路径，任何一段是 . 或 .. 就在预检拒收，原因说清“凭据路径不能带 .. 或 .”；预检和写入用同一个路径字面，不各自化简。
        实例里的相对写法（state/credlink/../x.json）、实例外的绝对写法、带 . 的、路上根本没有软链的，都一样：generate 没过、实例和实例外逐字节不变、
        不建工作目录、不留暂存目录、不跑 scaffold、secret 哪儿都没落盘。对照：不带 .. 和 . 的普通路径照常完成，凭据按 config 里写的那个字面写进去、一创建就是 0600。"""
        case = self.root / "case"; case.mkdir()
        self.inst, self.work = case / "inst", case / "work"
        self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())     # 真 scaffold：实例里有它自己建的那套链接
        base, cfg, other = self.root / "base", self.inst / "config.json", self.root / "elsewhere"
        shutil.copytree(self.inst, base, symlinks=True)
        real, wecom = other / "cred-real", {"im": "wecom", "owner_userid": "owner1", "bot_id": "bot-1", "bot_secret": "wecom-secret-1"}

        def set_credentials(value):
            """config.json 里企微的自定义凭据路径。"""
            c = json.loads(cfg.read_text(encoding="utf-8")); c["channels"]["wecom"]["credentials"] = value
            cfg.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        def secret_on_disk():
            return [p for d in (case, other) if d.exists() for p in d.rglob("*") if p.is_file() and not p.is_symlink() and b"wecom-secret-1" in p.read_bytes()]
        shapes = [   # 名字 → （实例外怎么摆，config.json 里凭据路径的写法）
            ("outside-missing-dotdot", lambda: os.symlink(real, other / "credlink"), str(other / "missing" / ".." / "credlink" / "wecom-credentials.json")),   # 复现的原样
            ("outside-dotdot", lambda: None, str(real / ".." / "cred-real" / "wecom-credentials.json")),   # 路上没有软链也拒
            ("outside-dot", lambda: None, str(real) + "/./wecom-credentials.json"),   # 用字符串拼：pathlib 的 / 会把 . 段吞掉
            ("inside-dotdot", lambda: (self.inst / "state" / "credlink").mkdir(), "state/credlink/../wecom-credentials.json"),   # 相对写法按实例目录拼
            ("inside-dot", lambda: None, "state/./wecom-credentials.json"),
        ]
        for name, arrange, value in shapes:
            for d in (self.inst, other, self.work):
                if d.is_symlink() or d.exists(): shutil.rmtree(d)
            shutil.copytree(base, self.inst, symlinks=True)
            real.mkdir(parents=True); arrange(); set_credentials(value)
            shown = value if os.path.isabs(value) else os.path.join(self.inst, value)     # 预检点名的字面：相对写法按实例目录拼出来的那个
            seg = ".." if ".." in shown.split(os.sep) else "."
            before, before_out = tree(case), tree(other)
            self.scaffold_calls.clear(); self.quiet()
            got = self.run_wizard(self.answers(name="新名字", **wecom))
            out, err = self.out.getvalue(), self.err.getvalue()
            with self.subTest(shape=name):
                self.assertNotIn("Traceback", out + err)
                self.assertFalse(got["ok"], (out + err)[-1500:]); self.assertEqual(got["failed_step"], "generate")
                self.assertEqual(tree(case), before, "开工前拒绝，实例却变了"); self.assertEqual(tree(other), before_out, "开工前拒绝，实例外的文件却变了")
                self.assertFalse(self.work.exists(), "被拒了却建了工作目录")
                self.assertEqual(self.scaffold_calls, [], "被拒了却跑了 scaffold")
                self.assertEqual([x for x in os.listdir(case) if "yb-setup" in x], [], "留下了暂存目录")
                self.assertEqual(secret_on_disk(), [], "被拒了却把 secret 落了盘")
                self.assertNotIn("实例已生成，但凭据没写进去", err)   # 不是换入之后才拒
                self.assertIn(f"{shown}：凭据路径不能带 .. 或 .（有一段是 {seg}）：在 config.json 里去掉那一段后重跑", err)
                self.assertIn("没有开始生成，实例没有改动", err); self.assertIn("不带 .. 和 . 的路径后重跑", err)
                self.assertEqual(json.loads(cfg.read_text(encoding="utf-8"))["channels"]["wecom"]["credentials"], value, "config.json 被改了")
        # 对照：同一个目录、不带 .. 和 . 的普通路径照常完成；预检和写入是同一个字面——config.json 里记的、盘上写的就是它
        for d in (self.inst, other, self.work):
            if d.is_symlink() or d.exists(): shutil.rmtree(d)
        shutil.copytree(base, self.inst, symlinks=True)
        plain = str(real / "wecom-credentials.json"); real.mkdir(parents=True); set_credentials(plain)
        got = self.run_wizard(self.answers(name="对照", **wecom))
        self.assertTrue(got["ok"], self.out.getvalue() + self.err.getvalue())
        self.assertEqual(json.loads(cfg.read_text(encoding="utf-8"))["channels"]["wecom"]["credentials"], plain)
        self.assertEqual(sorted(os.listdir(real)), ["wecom-credentials.json"])
        written = real / "wecom-credentials.json"
        self.assertEqual(json.loads(written.read_text(encoding="utf-8")), {"bot_id": "bot-1", "secret": "wecom-secret-1"})
        self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)
        # 不是绝对路径的凭据路径也拒（向导里实例目录总是绝对路径、相对写法按它拼，走不到这里；直接点名 link_check）
        wiz = S.Wizard(answers=self.answers(), interactive=False, out=self.out, err=self.err, env=dict(self.env), im_validator=self.validator)
        self.addCleanup(wiz.close)
        with self.assertRaises(S.StepFailure) as cm: wiz.link_check(str(self.inst), ["state/../wecom-credentials.json"])
        self.assertIn("state/../wecom-credentials.json：凭据路径必须是绝对路径", cm.exception.why); self.assertIn("凭据路径不能带 .. 或 .", cm.exception.why)

    def test_write_layer_refuses_symlink_parents_and_hardlinks(self):
        """写入层兜底（预检之后有人换了软链或硬链接进来）：向导直接写进实例的凭据走 wfpath 的逐级助手。
        凭据路径的父目录是软链、凭据文件有硬链接（内容没变只改权限、内容变了重写都一样）、现有文件是软链，一律拒（wfpath.WriteRefused），
        实例外的文件正文和权限不变，实例里不留临时文件；普通文件照常写、照常改权限。"""
        self.inst.mkdir(); (self.inst / "state").mkdir(); outside = self.root / "outside"; outside.mkdir()
        wiz = S.Wizard(answers=self.answers(), interactive=False, out=self.out, err=self.err, env=dict(self.env), im_validator=self.validator)
        self.addCleanup(wiz.close); wiz.inst_dir = str(self.inst)
        def outside_state():
            return {str(x): (x.read_bytes(), stat.S_IMODE(x.stat().st_mode)) for x in sorted(outside.rglob("*")) if x.is_file()} | {"dirs": sorted(p.name for p in outside.iterdir())}
        # 1) 父目录软链：state/credlink → 实例外目录（第十一轮复现：secret 写进了实例外）
        os.symlink(outside, self.inst / "state" / "credlink"); before = outside_state()
        with self.assertRaises(S.wfpath.WriteRefused) as cm:
            wiz.write_credentials_if_changed(str(self.inst / "state" / "credlink" / "wecom-credentials.json"), {"bot_id": "b1", "secret": "wecom-secret-1"})
        self.assertEqual((cm.exception.kind, cm.exception.where), ("symlink", "state/credlink"))
        self.assertEqual(outside_state(), before, "父目录是软链，却往实例外写了")
        self.assertEqual(sorted(os.listdir(self.inst / "state")), ["credlink"])
        # 2) 硬链接，内容没变：以前 chmod 0600 把实例外同一个 inode 的权限也改了
        cred = self.inst / "state" / "feishu-credentials.json"; body = json.dumps({"app_id": "cli_test", "app_secret": "feishu-secret-1"}, ensure_ascii=False)
        cred.write_text(body, encoding="utf-8"); os.link(cred, outside / "hard.json"); os.chmod(cred, 0o644)
        before = outside_state()
        with self.assertRaises(S.wfpath.WriteRefused) as cm: wiz.write_credentials_if_changed(str(cred), json.loads(body))
        self.assertEqual(cm.exception.kind, "hardlink")
        # 3) 硬链接，内容变了：重写也拒
        with self.assertRaises(S.wfpath.WriteRefused) as cm: wiz.write_credentials_if_changed(str(cred), {"app_id": "cli_test", "app_secret": "another-secret-2"})
        self.assertEqual(cm.exception.kind, "hardlink")
        self.assertEqual(outside_state(), before, "有硬链接的凭据，实例外那份却变了")
        self.assertEqual(cred.read_text(encoding="utf-8"), body); self.assertEqual(stat.S_IMODE(cred.stat().st_mode), 0o644)
        # 4) 现有文件是软链
        (self.inst / "state" / "alias.json").symlink_to(outside / "hard.json")
        with self.assertRaises(S.wfpath.WriteRefused) as cm: wiz.write_credentials_if_changed(str(self.inst / "state" / "alias.json"), {"a": 1})
        self.assertEqual(cm.exception.kind, "symlink"); self.assertEqual(outside_state(), before)
        # 对照：普通文件没变只改权限（inode 不变），新文件一创建就是 0600
        plain = self.inst / "state" / "plain.json"; plain.write_text(body, encoding="utf-8"); os.chmod(plain, 0o644); ino = plain.stat().st_ino
        wiz.write_credentials_if_changed(str(plain), json.loads(body))
        self.assertEqual((plain.stat().st_ino, stat.S_IMODE(plain.stat().st_mode)), (ino, 0o600))
        new = self.inst / "state" / "new" / "deep" / "wecom-credentials.json"
        wiz.write_credentials_if_changed(str(new), {"bot_id": "b1", "secret": "wecom-secret-1"})
        self.assertEqual(stat.S_IMODE(new.stat().st_mode), 0o600); self.assertEqual(json.loads(new.read_text(encoding="utf-8")), {"bot_id": "b1", "secret": "wecom-secret-1"})
        self.assertEqual([x for x in os.listdir(self.inst / "state") if ".tmp" in x], [], "留下了临时文件")
        self.assertEqual(outside_state(), before)

    def test_scaffold_own_links_are_not_foreign_and_a_rerun_completes(self):
        """scaffold 自己建的链接不算外来软链：重跑照常完成，顶层还是它那套（current → releases/<序号>-<提交>，代码和钩子 → current/<同名>），
        新内容照常写进实例里的普通文件；老 release 里它建的钩子链接也还是链接（换入时不换它们）。"""
        self.assertTrue(self.run_wizard(self.answers(name="第一次"), scaffold_runner=None)["ok"], self.err.getvalue())
        own = S.scaffold_links()
        def release_links():
            return {os.path.join(d, n): os.readlink(os.path.join(d, n)) for d, dirs, files in os.walk(self.inst / "releases", followlinks=False) for n in dirs + files if os.path.islink(os.path.join(d, n))}
        old = release_links()
        self.assertTrue(old, "release 里该有 scaffold 建的钩子链接")
        self.quiet()
        got = self.run_wizard(self.answers(name="第二次"), scaffold_runner=None)
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertRegex(os.readlink(self.inst / "current"), S.Wizard.SCAFFOLD_CURRENT)
        for name in own: self.assertEqual(os.readlink(self.inst / name), os.path.join("current", name), name)
        self.assertEqual(json.loads((self.inst / "config.json").read_text(encoding="utf-8"))["name"], "第二次")
        after = release_links()
        for p, t in old.items(): self.assertEqual(after.get(p), t, f"老 release 里 scaffold 建的链接被换了：{p}")
        self.assertEqual(self.holders(), [], "成功之后不该留下暂存目录")

    def test_the_command_line_exits_non_zero_when_a_foreign_symlink_is_refused(self):
        """命令行入口走一遍复审第十轮的复现（bridge.py 链到实例外的重要文件）：rc 非 0，提示点名这条软链和它指向哪里，重要文件和实例都没动。"""
        self.assertTrue(self.run_wizard(scaffold_runner=None)["ok"], self.err.getvalue())
        real = self.root / "outside" / "important.py"; real.parent.mkdir(); real.write_text("important\n", encoding="utf-8")
        p = self.inst / "bridge.py"; p.unlink(); p.symlink_to(real)
        before = tree(self.inst)
        path = self.root / "answers.json"; path.write_text(json.dumps(self.answers(name="新名字")), encoding="utf-8")
        self.quiet()
        rc = S.main(["--answers", str(path)], out=self.out, err=self.err, env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
        self.assertNotEqual(rc, 0)
        self.assertIn(f"{p} → {real}", self.err.getvalue())
        self.assertEqual(real.read_text(encoding="utf-8"), "important\n")
        self.assertEqual(tree(self.inst), before)
        self.assertEqual(self.scaffold_calls, [])

    def test_rollback_never_deletes_a_swapped_file_whose_backup_is_missing(self):
        """换入中途失败，回滚时发现某个已经换成新的文件的备份不见了：那一份绝不删（留着新值），别的照常还原；
        哪一条没还原、备份留在哪都要说出来，带着备份的暂存目录不撤。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        before = tree(self.inst, touched=False)
        real, holder, victim = os.rename, [], []
        self.assertEqual([x for x in os.listdir(self.root) if "yb-setup" in x], [], "上一次成功之后不该留暂存目录")
        jp = self.inst / ".yb-setup-journal.json"
        def lose_backup_then_fail(src, dst):
            # 第 3 次换入时：日志里已经换过、有备份的最后那一条，把它的备份拿掉，再让这一下换入失败
            swapped = [e for e in json.loads(jp.read_text(encoding="utf-8"))["entries"] if e.get("done") and e.get("bak")] if os.path.isfile(jp) else []
            if not holder and len(swapped) >= 2:
                holder[:] = [x for x in os.listdir(self.root) if "yb-setup" in x]
                victim.append(swapped[-1]); os.unlink(swapped[-1]["bak"])
                raise OSError(errno.ENOSPC, "No space left on device", dst)
            return real(src, dst)
        with mock.patch.object(S.os, "rename", lose_backup_then_fail):
            got = self.run_wizard(self.answers(name="改名后"), scaffold_runner=None)
        self.assertTrue(victim, "没等到有两条换过的：故障没注入上")
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "generate")
        self.assertIn("备份找不到了", self.err.getvalue(), "没还原的那一条要点名")
        self.assertIn(os.path.basename(victim[0]["final"]), self.err.getvalue(), "点名的是丢了备份的那一个")
        self.assertIn("留在这里", self.err.getvalue(), "备份留在哪要说清")
        self.assertIn("没还原的见上面的回滚提示", self.err.getvalue())
        after, rel = tree(self.inst, touched=False), os.path.relpath(victim[0]["final"], self.inst)
        self.assertNotEqual(after.pop(rel), before.pop(rel), "备份不见了的那一份被删了或者被改了：该留着换进来的新值")
        self.assertEqual(after, before, "别的没还原")
        self.assertEqual(len(holder), 1, "有没还原的说明时，带着备份的暂存目录该留着")
        shutil.rmtree(os.path.join(self.root, holder[0]))

    def test_a_missing_backup_for_an_unswapped_file_counts_as_restored(self):
        """备份不见了、可那一条还没换到（实例里就是原来那份，指纹对得上）：算已经还原，不报备份找不到，实例回到生成前，不留暂存目录。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        before = tree(self.inst, touched=False)
        real, moves = os.rename, []
        def lose_backup_then_fail(src, dst):
            moves.append(dst)
            if len(moves) == 2:
                holder = [x for x in os.listdir(self.root) if "yb-setup" in x]
                victim = next(e for e in json.loads((self.inst / ".yb-setup-journal.json").read_text(encoding="utf-8"))["entries"] if e["final"] == str(dst))
                self.assertTrue(victim["bak"] and victim["done"] is False and os.path.lexists(victim["bak"]), "这一下要换的是一个还没换的、有备份的文件")
                os.unlink(victim["bak"])
                raise OSError(errno.ENOSPC, "No space left on device", dst)
            return real(src, dst)
        with mock.patch.object(S.os, "rename", lose_backup_then_fail):
            got = self.run_wizard(self.answers(name="改名后"), scaffold_runner=None)
        self.assertFalse(got["ok"])
        self.assertNotIn("备份找不到了", self.err.getvalue())
        self.assertEqual(tree(self.inst, touched=False), before)
        self.assertEqual([x for x in os.listdir(self.root) if "yb-setup" in x], [], "还原成功后不该留下暂存目录")

    def test_swap_in_killed_by_sigkill_is_rolled_back_by_the_journal_on_the_next_run(self):
        """换入到第 2 条后进程被 SIGKILL（回滚代码根本没跑到）：实例里留着换入日志，实例是半截的。
        下一次运行开头先按日志只用 rename 还原：这一次随后的生成失败时，实例和被杀之前逐字节一样，日志和残留的暂存目录都清掉；
        暂存目录里从头到尾没有凭据明文；再跑一次照常生成成功。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        before = tree(self.inst, touched=False)
        site, moves, check = self.root / "site", self.root / "moves.jsonl", self.root / "check.py"
        site.mkdir()
        check.write_text("def check(channel, creds):\n    return {'ok': True, 'data': {'bot_open_id': 'ou_bot', 'bot_name': 'x'}}\n", encoding="utf-8")
        # 真进程里的故障注入（YB_TEST_KILL 说杀在哪一下之后）：config.json = 那个文件换进实例之后；release = 新的 release 目录落地之后；
        # current = 切 current 的 rename 之后；symlink = 切 current 的软链建好、还没 rename；别的值 = 不杀。换进实例的每次 rename 记进 moves
        (site / "sitecustomize.py").write_text(
            "import os, signal\n"
            "_rename, _symlink = os.rename, os.symlink\n"
            f"INST, MOVES, MODE = {str(self.inst)!r}, {str(moves)!r}, os.environ.get('YB_TEST_KILL')\n"
            "def hit(kind, dst):\n"
            "    if not str(dst).startswith(INST + os.sep): return False\n"
            "    if kind == 'symlink': return MODE == 'symlink' and os.path.basename(dst).startswith('.current.')\n"
            "    with open(MOVES, 'a') as f: f.write(dst + '\\n'); f.flush(); os.fsync(f.fileno())\n"
            "    base = os.path.basename(dst)\n"
            "    return (MODE == 'release' and str(dst).startswith(INST + os.sep + 'releases' + os.sep)) or (MODE not in ('', None, 'release', 'symlink') and base == MODE)\n"
            "def rename(src, dst, *a, **k):\n"
            "    r = _rename(src, dst, *a, **k)\n"
            "    if os.sep + 'backup' + os.sep not in str(src) and hit('rename', dst): os.kill(os.getpid(), signal.SIGKILL)\n"   # 回滚是把备份 rename 回去：那一回不算
            "    return r\n"
            "def symlink(target, dst, *a, **k):\n"
            "    r = _symlink(target, dst, *a, **k)\n"
            "    if hit('symlink', dst): os.kill(os.getpid(), signal.SIGKILL)\n"
            "    return r\n"
            "os.rename, os.symlink = rename, symlink\n", encoding="utf-8")
        env = dict(self.env, PYTHONPATH=str(site), YB_SETUP_IM_CHECK=f"{check}:check")
        def go(answers, **extra):
            path = self.root / "answers.json"
            path.write_text(json.dumps(answers), encoding="utf-8")
            e = dict(env); e.update(extra)
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "setup.py"), "--answers", str(path)], env=e, capture_output=True, text=True, timeout=90)
        killed = go(self.answers(name="新名字"), YB_TEST_KILL="config.json")
        self.assertEqual(killed.returncode, -9, killed.stderr)
        self.assertEqual(moves.read_text(encoding="utf-8").splitlines(), [str(self.inst / "config.json")])
        self.assertTrue((self.inst / ".yb-setup-journal.json").is_file(), "被杀之后换入日志该留在实例里")
        holders = [x for x in os.listdir(self.root) if "yb-setup" in x]
        self.assertEqual(len(holders), 1)
        for d, _dirs, files in os.walk(self.root / holders[0]):
            for n in files:
                p = os.path.join(d, n)
                if not os.path.islink(p): self.assertNotIn(b"feishu-secret-1", Path(p).read_bytes(), f"暂存目录里有凭据明文：{p}")
        blocker = self.root / "blocker"
        blocker.write_text("file", encoding="utf-8")
        blocked = go(self.answers(name="新名字", workdir=str(blocker / "sub")), YB_TEST_KILL="0")
        self.assertNotEqual(blocked.returncode, 0)
        out = blocked.stdout + blocked.stderr
        self.assertIn("先按换入日志回滚", out)
        self.assertIn("实例已回滚到上次换入之前的样子", out)
        self.assertIn("清掉了上次被打断的运行留下的暂存目录", out)
        self.assertEqual(tree(self.inst, touched=False), before, "按日志回滚后实例没回到被杀之前的样子")
        self.assertFalse(os.path.lexists(self.inst / ".yb-setup-journal.json"), "全部还原后换入日志该删掉")
        self.assertEqual([x for x in os.listdir(self.root) if "yb-setup" in x], [], "残留的暂存目录该清掉")
        good = go(self.answers(name="新名字"))
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(json.loads((self.inst / "config.json").read_text(encoding="utf-8"))["name"], "新名字")
        self.assertEqual(stat.S_IMODE((self.inst / "state" / "feishu-credentials.json").stat().st_mode), 0o600)

    def test_current_is_switched_last_and_the_service_start_rolls_back_after_a_kill(self):
        """current 留到最后才切：新的 release 目录整个落地之后才轮到它。被杀在它前面时 current 还指着旧的 release，新 release 是完整的；
        被杀在它之后、或切它的软链建好还没 rename 的中间，由 scripts/recover_install.py（服务单元的 ExecStartPre，真进程）按日志回滚：
        只写一行原因，实例回到被杀之前逐字节的样子，临时名也清掉。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        before = tree(self.inst, touched=False)
        old = os.readlink(self.inst / "current")
        site, moves, check = self.root / "site", self.root / "moves.jsonl", self.root / "check.py"
        site.mkdir()
        check.write_text("def check(channel, creds):\n    return {'ok': True, 'data': {'bot_open_id': 'ou_bot', 'bot_name': 'x'}}\n", encoding="utf-8")
        # 故障注入同上一个测试：YB_TEST_KILL 说杀在哪一下之后
        (site / "sitecustomize.py").write_text(
            "import os, signal\n"
            "_rename, _symlink = os.rename, os.symlink\n"
            f"INST, MODE = {str(self.inst)!r}, os.environ.get('YB_TEST_KILL')\n"
            "def hit(kind, dst):\n"
            "    if not str(dst).startswith(INST + os.sep): return False\n"
            "    if kind == 'symlink': return MODE == 'symlink' and os.path.basename(dst).startswith('.current.')\n"
            "    return (MODE == 'release' and str(dst).startswith(INST + os.sep + 'releases' + os.sep)) or (MODE == 'current' and os.path.basename(dst) == 'current')\n"
            "def rename(src, dst, *a, **k):\n"
            "    r = _rename(src, dst, *a, **k)\n"
            "    if os.sep + 'backup' + os.sep not in str(src) and hit('rename', dst): os.kill(os.getpid(), signal.SIGKILL)\n"   # 回滚是把备份 rename 回去：那一回不算
            "    return r\n"
            "def symlink(target, dst, *a, **k):\n"
            "    r = _symlink(target, dst, *a, **k)\n"
            "    if hit('symlink', dst): os.kill(os.getpid(), signal.SIGKILL)\n"
            "    return r\n"
            "os.rename, os.symlink = rename, symlink\n", encoding="utf-8")
        env = dict(self.env, PYTHONPATH=str(site), YB_SETUP_IM_CHECK=f"{check}:check")
        def go(mode):
            path = self.root / "answers.json"
            path.write_text(json.dumps(self.answers(name=f"改名后-{mode}")), encoding="utf-8")
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "setup.py"), "--answers", str(path)], env=dict(env, YB_TEST_KILL=mode),
                                  capture_output=True, text=True, timeout=90)
        def recover():   # 服务单元的 ExecStartPre 那一行，原样起一个真进程
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=self.env, capture_output=True, text=True, timeout=60)
        names = lambda d: sorted(str(p.relative_to(d)) for p in d.rglob("*"))
        old_dir = self.inst / "releases" / os.path.basename(old)
        for mode in ("release", "current", "symlink"):
            with self.subTest(kill=mode):
                moves.write_text("", encoding="utf-8")
                killed = go(mode)
                self.assertEqual(killed.returncode, -9, killed.stdout + killed.stderr)
                journal_file = self.inst / ".yb-setup-journal.json"
                self.assertTrue(journal_file.is_file(), "被杀之后换入日志该留在实例里")
                journal = json.loads(journal_file.read_text(encoding="utf-8"))
                new = [x for x in os.listdir(self.inst / "releases") if x != old_dir.name]
                self.assertEqual(len(new), 1)
                self.assertEqual(names(self.inst / "releases" / new[0]), names(old_dir), "被杀的时候新的 release 目录该是完整的")
                current = [e for e in journal["entries"] if e["final"] == str(self.inst / "current")]
                self.assertEqual(len(current), 1)
                self.assertEqual(journal["entries"][-1]["final"], str(self.inst / "current"), "current 该排在换入的最后一条")
                if mode == "symlink":   # 软链建在临时名上、还没 rename：current 还是旧的，临时名留着，记在日志里
                    self.assertEqual(os.readlink(self.inst / "current"), old)
                    self.assertTrue(os.path.islink(current[0]["tmp"]), "临时名该记进换入日志")
                else:
                    self.assertEqual(os.readlink(self.inst / "current") == old, mode == "release", "release 落地之后 current 还该是旧的；切过之后才是新的")
                    self.assertFalse(current[0].get("done"), "被杀在 rename 和记账之间：日志还没来得及记这一条换过了，回滚照样按备份还原")
                got = recover()
                self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
                self.assertEqual(got.stderr, "")
                self.assertEqual(len(got.stdout.splitlines()), 1, "原因只写一行：" + got.stdout)
                self.assertIn("服务启动前", got.stdout)
                self.assertIn(str(journal_file), got.stdout)
                self.assertEqual(tree(self.inst, touched=False), before, f"{mode}：回滚后实例没回到被杀之前的样子")
                self.assertEqual(os.readlink(self.inst / "current"), old)
                self.assertEqual(os.listdir(self.inst / "releases"), [old_dir.name])
                self.assertFalse(os.path.lexists(journal_file), "全部还原后换入日志该删掉")
                self.assertEqual([n for n in os.listdir(self.inst) if n.startswith(".current.")], [], "切 current 的临时名没清掉")

    def test_journal_with_an_invalid_entry_is_corrupt_and_nothing_is_touched(self):
        """换入日志合法 JSON 但有条目不合格（复审复现：替换的条目 bak 坏成 null）：恢复脚本不把这一条当成新增的删掉，
        整份按损坏处理：实例里的文件一个都不动，退出码不是 0，原因说清是哪一条、为什么，日志留着；向导照这样拒跑、也不动实例。
        新增的条目（kind 明确是 null）照旧拿掉。"""
        self.inst.mkdir()
        cfg = self.inst / "config.json"; cfg.write_text('{"name": "改到一半"}\n', encoding="utf-8")
        (self.inst / "added.json").write_text("new\n", encoding="utf-8")
        self.bak_dir = os.path.join(self.root, ".inst.yb-setup-test0000", "backup"); os.makedirs(self.bak_dir)
        journal_file = self.inst / ".yb-setup-journal.json"
        def entry(**kw): return {"final": str(cfg), "kind": "file", "whole": False, "done": True, **kw}
        bad = {"bak 坏成 null": entry(bak=None), "没写 kind": {"final": str(cfg), "bak": None, "done": True},
               "备份不在本实例的备份目录里": entry(bak="/etc/passwd"), "备份目录不是这个实例的": entry(bak=os.path.join(self.root, "elsewhere", "backup", "0000-config.json")),
               "新增的却带着备份": entry(kind=None, bak=os.path.join(self.bak_dir, "0000-config.json")), "kind 不认识": entry(kind="weird", bak=os.path.join(self.bak_dir, "0000-config.json"))}
        for why, e in bad.items():
            with self.subTest(why=why):
                journal_file.write_text(json.dumps({"inst": str(self.inst), "backup": self.bak_dir, "entries": [e, {"final": str(self.inst / "added.json"), "bak": None, "kind": None, "done": True}]}), encoding="utf-8")
                before = tree(self.inst)
                got = subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=self.env, capture_output=True, text=True, timeout=60)
                self.assertNotEqual(got.returncode, 0, why)
                self.assertEqual(got.stderr, "", why)
                self.assertIn("不合格", got.stdout, why); self.assertIn(str(journal_file), got.stdout, why)
                self.assertIn("一个都没动", got.stdout, why)
                self.assertEqual(tree(self.inst), before, f"{why}：按损坏处理的日志不该动实例里的任何文件")
                wizard = self.run_wizard(self.answers())
                self.assertFalse(wizard["ok"], why)
                self.assertIn("不合格", self.err.getvalue(), why)
                self.assertEqual(tree(self.inst), before, f"{why}：向导拒跑时也不该动实例")
        journal_file.write_text(json.dumps({"inst": str(self.inst), "backup": self.bak_dir, "entries": [
            {"final": str(self.inst / "added.json"), "bak": None, "kind": None, "done": True}]}), encoding="utf-8")
        got = subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual((got.returncode, got.stderr), (0, ""), got.stdout)
        self.assertEqual(cfg.read_text(encoding="utf-8"), '{"name": "改到一半"}\n', "替换过的文件原样留着")
        self.assertFalse(os.path.lexists(self.inst / "added.json"), "kind 明确是新增的才拿掉")

    def test_rollback_by_the_journal_refuses_to_go_through_a_symlinked_level(self):
        """按换入日志回滚之前，把回滚要经过的每条路径从实例根一级一级看一遍（复审第十二轮复现：actions 是指向实例外的软链时，
        恢复脚本按日志把实例外的文件、整个目录删掉了）：任何一级是软链就整份不动——实例里的文件、实例外的文件和目录连 inode 时间都不变，
        日志和备份留着，退出码不是 0，原因点名卡在哪一级、指向哪里。恢复脚本（服务单元的 ExecStartPre）和向导开头都这样；
        把那一级换成普通目录后重跑，照常回滚。"""
        recover = lambda: subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=self.env, capture_output=True, text=True, timeout=60)
        journal_file, old, new = self.inst / ".yb-setup-journal.json", '{"name": "原来"}\n', '{"name": "改到一半"}\n'
        for why, leaf in (("新增的文件", "newfile"), ("新增的整个目录", "newdir"), ("替换的文件", "replaced.json")):
            with self.subTest(哪一条=why):
                shutil.rmtree(self.inst, ignore_errors=True); self.inst.mkdir()
                (self.inst / "config.json").write_text(new, encoding="utf-8")
                bak_dir = self.root / ".inst.yb-setup-test0000" / "backup"; shutil.rmtree(bak_dir.parent, ignore_errors=True); bak_dir.mkdir(parents=True)
                outside = self.root / "outside-actions"; shutil.rmtree(outside, ignore_errors=True); outside.mkdir()
                victim = outside / leaf
                if leaf == "newdir": victim.mkdir(); (victim / "inner").write_text("VICTIM\n", encoding="utf-8")
                elif leaf == "newfile": victim.write_text("VICTIM\n", encoding="utf-8")
                else: victim.write_text(new, encoding="utf-8"); (bak_dir / "0000-replaced.json").write_text(old, encoding="utf-8")
                os.symlink(outside, self.inst / "actions")
                final = self.inst / "actions" / leaf
                journal_file.write_text(json.dumps({"inst": str(self.inst), "backup": str(bak_dir), "entries": [
                    {"final": str(final), "bak": str(bak_dir / "0000-replaced.json") if leaf == "replaced.json" else None,
                     "kind": "file" if leaf == "replaced.json" else None, "whole": False, "done": True}]}), encoding="utf-8")
                before, was_outside, was_link = tree(self.inst), tree(outside), os.readlink(self.inst / "actions")
                got = recover()
                self.assertNotEqual(got.returncode, 0, why); self.assertEqual(got.stderr, "", why)
                self.assertEqual(len(got.stdout.splitlines()), 1, "原因只写一行：" + got.stdout)
                for word in ("服务启动前", "软链接", str(self.inst / "actions"), was_link, "实例外", "普通文件或目录"):
                    self.assertIn(word, got.stdout, word)
                self.assertEqual(tree(self.inst), before, f"{why}：恢复脚本不该动实例里的任何东西"); self.assertEqual(tree(outside), was_outside, f"{why}：实例外的{leaf}不该被删")
                self.out.seek(0); self.out.truncate(0); self.err.seek(0); self.err.truncate(0)
                self.assertFalse(self.run_wizard(self.answers())["ok"], why)
                for word in ("软链接", str(self.inst / "actions"), was_link, "这次不动实例"): self.assertIn(word, self.err.getvalue(), word)
                self.assertEqual((tree(self.inst), tree(outside)), (before, was_outside), f"{why}：向导拒跑时也不该动实例和实例外的东西")
                os.unlink(self.inst / "actions"); (self.inst / "actions").mkdir(); shutil.move(str(victim), str(final))   # 换成普通目录后重跑
                again = recover()
                self.assertEqual((again.returncode, again.stderr), (0, ""), again.stdout); self.assertFalse(os.path.lexists(journal_file), "照常回滚完日志该删掉")
                if leaf == "replaced.json": self.assertEqual(final.read_text(encoding="utf-8"), old, "备份换回去了")
                else: self.assertFalse(os.path.lexists(final), f"{leaf} 该拿掉")
        with self.subTest(哪一条="备份所在的目录"):
            shutil.rmtree(self.inst, ignore_errors=True); self.inst.mkdir()
            (self.inst / "config.json").write_text(new, encoding="utf-8")
            holder = self.root / ".inst.yb-setup-test0000"; bak_dir = holder / "backup"; shutil.rmtree(holder, ignore_errors=True); bak_dir.mkdir(parents=True)
            final = self.inst / "config.json"
            journal_file.write_text(json.dumps({"inst": str(self.inst), "backup": str(bak_dir), "entries": [
                {"final": str(final), "bak": str(bak_dir / "0000-config.json"), "kind": "file", "whole": False, "done": True}]}), encoding="utf-8")
            outside = self.root / "outside-backup"; outside.mkdir(); (outside / "0000-config.json").write_text(old, encoding="utf-8")
            bak_dir.rmdir(); os.symlink(outside, bak_dir)     # 备份目录成了指向实例外的软链：按日志 rename 会把实例外的文件挪走
            before, was_outside = tree(self.inst), tree(outside)
            got = recover()
            self.assertNotEqual(got.returncode, 0); self.assertEqual(got.stderr, "", got.stdout)
            self.assertIn(str(bak_dir) + "（→ " + str(outside) + "）", got.stdout)
            self.assertEqual((tree(self.inst), tree(outside), final.read_text(encoding="utf-8")), (before, was_outside, new))
            bak_dir.unlink(); holder.rmdir(); os.symlink(outside, holder)     # 暂存目录自己成了指向实例外的软链：一样拒
            before = tree(self.inst)
            got = recover()
            self.assertNotEqual(got.returncode, 0); self.assertIn(str(holder) + "（→ " + str(outside) + "）", got.stdout)
            self.assertEqual(tree(self.inst), before)
            os.unlink(holder)   # 暂存目录被手工删了：不算核不了，照常按日志回滚，这一条由回滚自己按备份丢了报出来
            got = recover()
            self.assertNotEqual(got.returncode, 0); self.assertNotIn("看不了", got.stdout); self.assertIn("没能还原", got.stdout); self.assertIn(str(final) + "（备份找不到了）", got.stdout)
            self.assertEqual(final.read_text(encoding="utf-8"), new); self.assertTrue(os.path.lexists(journal_file), "没还原干净的日志留着")
        shutil.rmtree(self.inst, ignore_errors=True); shutil.rmtree(self.root / "outside-actions", ignore_errors=True); shutil.rmtree(self.root / "outside-backup", ignore_errors=True)
        self.inst.mkdir(); (self.inst / "config.json").write_text('{"name": "改到一半"}\n', encoding="utf-8")   # 新实例第一次装到一半：current、指向 current/ 的那几个本来就是软链，回滚只拿掉链接自己
        (self.inst / "current").symlink_to("releases/0001-abc"); (self.inst / "bridge.py").symlink_to("current/bridge.py")
        (self.inst / ".current.4321.lnk").symlink_to("releases/0001-abc")
        journal_file.write_text(json.dumps({"inst": str(self.inst), "backup": str(self.root / ".inst.yb-setup-x" / "backup"), "entries": [
            {"final": str(self.inst / "releases" / "0001-abc"), "bak": None, "kind": "newdir", "done": True},
            {"final": str(self.inst / "current"), "bak": None, "kind": None, "whole": False, "done": True, "tmp": str(self.inst / ".current.4321.lnk")},
            {"final": str(self.inst / "bridge.py"), "bak": None, "kind": None, "whole": False, "done": True}]}), encoding="utf-8")
        sj = importlib.util.module_from_spec(importlib.util.spec_from_file_location("yb_setup_wizard_test_journal_link", ROOT / "app" / "setupjournal.py")); sj.__loader__.exec_module(sj)
        notes = []
        with mock.patch.object(os, "open", side_effect=PermissionError(13, "denied")):   # 要核的路径看不了：不当作没有软链，照样整份不动
            self.assertEqual(sj.recover(str(self.inst), lambda _text: None, notes.append, lambda key, **kw: key), (1, 1))
        self.assertEqual(notes, ["setup.journal_link_check_failed"])
        got = recover()
        self.assertEqual((got.returncode, got.stderr), (0, ""), got.stdout)
        self.assertEqual([n for n in os.listdir(self.inst) if n in ("current", "bridge.py", ".current.4321.lnk", ".yb-setup-journal.json")], [], "新放进来的软链照常拿掉，日志删掉")

    def test_journal_with_a_wrong_type_or_unknown_field_is_corrupt_and_nothing_is_touched(self):
        """换入日志是白名单整份校验（复审第七轮复现两处：restored 写成字符串 "yes"，tmp 写成数字 123）：
        每条的每个字段（必选和可选）都按固定的类型和取值核对，全在动任何文件之前做完。
        restored:"yes" 不再被当成还原过了（原来退出码 0、删了日志，被替换的文件还是新的）；tmp:123 不再先删掉后面的新增文件、再抛类型错误。
        有不认识的字段、类型不对、取值不对：整份按损坏处理——退出码不是 0、没有回溯、实例和备份一个字节不动、日志留着，原因说上是哪个字段。
        最后是对照：同样的条目字段都写对了（带着 tmp、sha）就照常回滚。"""
        self.inst.mkdir()
        cfg = self.inst / "config.json"; cfg.write_text('{"name": "改到一半"}\n', encoding="utf-8")
        (self.inst / "added.json").write_text("new\n", encoding="utf-8")
        (self.inst / "releases" / "old").mkdir(parents=True)
        os.symlink("releases/new", self.inst / "current")
        lnk = self.inst / ".current.4242.lnk"; os.symlink("releases/new", lnk)     # 切软链时先建出来的临时名：杀在 rename 之前留下的
        holder = self.root / ".inst.yb-setup-test0000"; self.bak_dir = holder / "backup"; self.bak_dir.mkdir(parents=True)
        old = '{"name": "原来的"}\n'.encode("utf-8")
        (self.bak_dir / "0000-config.json").write_bytes(old)
        os.symlink("releases/old", self.bak_dir / "0000-current")
        journal_file = self.inst / ".yb-setup-journal.json"
        file = lambda final, **kw: dict(final=final, kind="file", whole=False, done=True, **kw)
        def entries():
            return [file(str(cfg), bak=str(self.bak_dir / "0000-config.json"), sha=hashlib.sha256(old).hexdigest()),
                    dict(final=str(self.inst / "current"), kind="link", whole=False, done=True, bak=str(self.bak_dir / "0000-current"), sha="link:releases/old", tmp=str(lnk)),
                    {"final": str(self.inst / "added.json"), "bak": None, "kind": None, "whole": False, "sha": None, "done": True}]
        def journal(): return {"inst": str(self.inst), "backup": str(self.bak_dir), "entries": entries()}
        def put(i, key, value): return lambda j: j["entries"][i].__setitem__(key, value)
        bad = {"restored 写成字符串 yes": (put(0, "restored", "yes"), "restored"), "tmp 写成数字 123": (put(1, "tmp", 123), "tmp"),
               "tmp 指到实例外面": (put(1, "tmp", "/tmp/.current.1.lnk"), "tmp"), "不是 current 的条目带着 tmp": (put(0, "tmp", str(lnk)), "tmp"),
               "done 写成 1": (put(0, "done", 1), "done"), "whole 写成字符串": (put(0, "whole", "no"), "whole"),
               "多出不认识的字段": (put(0, "staged", "/elsewhere/staged"), "staged"), "新增的条目带着 sha": (put(2, "sha", "x"), "sha"),
               "sha 写成数字": (put(0, "sha", 123), "sha"), "sha 的样子不对": (put(0, "sha", "abc"), "sha"),
               "备份路径不是绝对路径": (put(0, "bak", "backup/0000-config.json"), None), "最终路径不是绝对路径": (put(0, "final", "config.json"), None),
               "新建的上级目录带着 whole": (lambda j: j["entries"].insert(0, {"final": str(self.inst / "state"), "bak": None, "kind": "newdir", "whole": False}), "whole"),
               "顶层多出不认识的字段": (lambda j: j.update(extra=1), "extra"), "顶层没写 inst": (lambda j: j.pop("inst"), "inst"),
               "顶层的 backup 不是路径": (lambda j: j.update(backup=None), "backup")}
        def run():
            before = (tree(self.inst), tree(holder))
            got = subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=self.env, capture_output=True, text=True, timeout=60)
            return before, got
        for why, (break_it, field) in bad.items():
            with self.subTest(why=why):
                j = journal(); break_it(j)
                journal_file.write_text(json.dumps(j), encoding="utf-8")
                before, got = run()
                self.assertNotEqual(got.returncode, 0, why)
                self.assertEqual(got.stderr, "", f"{why}：校验该在动文件之前做完，不该带着回溯退出")
                self.assertIn("不合格", got.stdout, why); self.assertIn(str(journal_file), got.stdout, why); self.assertIn("一个都没动", got.stdout, why)
                if field: self.assertIn(field, got.stdout, f"{why}：原因里要说上是哪个字段")
                self.assertEqual((tree(self.inst), tree(holder)), before, f"{why}：按损坏处理的日志不该动实例和备份里的任何文件")
                self.assertTrue((self.inst / "added.json").is_file(), f"{why}：新增的文件不该先被删掉")
                self.assertEqual(json.loads(journal_file.read_text(encoding="utf-8")), j, f"{why}：日志该原样留着")
        for why in ("restored 写成字符串 yes", "tmp 写成数字 123"):
            with self.subTest(向导=why):
                j = journal(); bad[why][0](j)
                journal_file.write_text(json.dumps(j), encoding="utf-8")
                before = (tree(self.inst), tree(holder))
                self.out.seek(0); self.out.truncate(0); self.err.seek(0); self.err.truncate(0)
                wizard = self.run_wizard(self.answers())
                self.assertFalse(wizard["ok"], why)
                self.assertIn("不合格", self.err.getvalue(), why)
                self.assertEqual((tree(self.inst), tree(holder)), before, f"{why}：向导拒跑时也不该动实例和备份")
        journal_file.write_text(json.dumps(journal()), encoding="utf-8")
        _before, good = run()
        self.assertEqual((good.returncode, good.stderr), (0, ""), good.stdout)
        self.assertFalse(os.path.lexists(journal_file), "字段都写对了就是合格的日志：全部还原后删掉")
        self.assertEqual(cfg.read_bytes(), old, "被替换的文件换回原来那份")
        self.assertEqual(os.readlink(self.inst / "current"), "releases/old", "软链换回原来那份")
        self.assertFalse(os.path.lexists(lnk), "切软链的临时名跟着这一条还原")
        self.assertFalse(os.path.lexists(self.inst / "added.json"), "新增的文件拿掉")

    def test_recovery_killed_before_its_progress_lands_leaves_no_journal_temp_file(self):
        """回滚每还原一条记一笔，记这一笔是写临时文件再 os.replace 换上去（复审第七轮复现）：恢复时杀在“临时文件写完、os.replace 之前”。
        那份 .yb-setup-journal.json.<hex>.tmp 是半截的旧进度，没有用处：重跑时恢复脚本清掉它——rc=0、实例回到换入之前逐字节的样子、不留临时文件；
        向导开头也清（日志和临时文件一起留着的时候，和只剩临时文件的时候），不再把它当暂存目录报 NotADirectoryError。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        before = tree(self.inst, touched=False)
        site, check = self.root / "site", self.root / "check.py"
        site.mkdir()
        check.write_text("def check(channel, creds):\n    return {'ok': True, 'data': {'bot_open_id': 'ou_bot', 'bot_name': 'x'}}\n", encoding="utf-8")
        # 故障注入：YB_TEST_KILL=config.json 是把 config.json 换进实例之后杀向导（同前面的测试）；=journal_tmp 是恢复脚本把记进度的那份临时文件写完、os.replace 之前杀恢复脚本
        (site / "sitecustomize.py").write_text(
            "import os, signal\n"
            "_rename, _replace = os.rename, os.replace\n"
            f"INST, MODE = {str(self.inst)!r}, os.environ.get('YB_TEST_KILL')\n"
            "def rename(src, dst, *a, **k):\n"
            "    r = _rename(src, dst, *a, **k)\n"
            "    if str(dst).startswith(INST + os.sep) and os.path.basename(dst) == MODE: os.kill(os.getpid(), signal.SIGKILL)\n"
            "    return r\n"
            "def replace(src, dst, *a, **k):\n"
            "    if MODE == 'journal_tmp' and str(dst) == INST + os.sep + '.yb-setup-journal.json': os.kill(os.getpid(), signal.SIGKILL)\n"
            "    return _replace(src, dst, *a, **k)\n"
            "os.rename, os.replace = rename, replace\n", encoding="utf-8")
        env = dict(self.env, PYTHONPATH=str(site), YB_SETUP_IM_CHECK=f"{check}:check")
        def wizard(mode, name="新名字"):
            path = self.root / "answers.json"
            path.write_text(json.dumps(self.answers(name=name)), encoding="utf-8")
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "setup.py"), "--answers", str(path)], env=dict(env, YB_TEST_KILL=mode), capture_output=True, text=True, timeout=90)
        def recover(mode=""):   # 服务单元的 ExecStartPre 那一行，原样起一个真进程
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=dict(env, YB_TEST_KILL=mode), capture_output=True, text=True, timeout=60)
        journal_file = self.inst / ".yb-setup-journal.json"
        tmps = lambda: [x for x in os.listdir(self.inst) if x.startswith(".yb-setup-journal.json.") and x.endswith(".tmp")]
        for goes_on in ("恢复脚本", "向导"):
            with self.subTest(接着跑=goes_on):
                self.assertEqual(wizard("config.json").returncode, -9)
                killed = recover("journal_tmp")
                self.assertEqual(killed.returncode, -9, killed.stdout + killed.stderr)
                self.assertTrue(journal_file.is_file() and len(tmps()) == 1, "杀在写完临时文件、换上去之前：日志和那一份临时文件都该留着")
                if goes_on == "恢复脚本":
                    again = recover()
                    self.assertEqual((again.returncode, again.stderr), (0, ""), again.stdout)
                else:
                    again = wizard("")
                    self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
                    self.assertIn("已回滚到上次换入之前", again.stdout + again.stderr)
                self.assertNotIn("NotADirectoryError", again.stdout + again.stderr)
                self.assertEqual(tmps(), [], f"{goes_on}：半截的临时文件该清掉，不留临时文件")
                self.assertFalse(os.path.lexists(journal_file), "全部还原后换入日志该删掉")
                if goes_on == "恢复脚本": self.assertEqual(tree(self.inst, touched=False), before, "重跑后实例没回到换入之前的样子")
        (self.inst / ".yb-setup-journal.json.0123456789abcdef.tmp").write_text("{\"inst\": ", encoding="utf-8")     # 只剩临时文件、没有日志（复审原样：上一次恢复收尾时被杀）
        only = wizard("")
        self.assertEqual((only.returncode, "NotADirectoryError" in only.stdout + only.stderr, tmps()), (0, False, []), only.stdout + only.stderr)

    def test_rollback_killed_after_its_first_rename_resumes_and_the_wizard_runs_again(self):
        """回滚自己被打断（复审复现）：换入后被 SIGKILL，服务启动前的恢复脚本按日志回滚，回滚的第一次 rename 之后又被 SIGKILL。
        那一条的备份已经用掉、日志还没来得及记：第二、三次都不再报“备份找不到了”，rc=0，实例回到换入之前逐字节的样子，日志删掉，
        向导照常能再跑。靠的是日志里记下的原来那份的指纹和每还原一条记一笔。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        before = tree(self.inst, touched=False)
        site, moves, check = self.root / "site", self.root / "moves.jsonl", self.root / "check.py"
        site.mkdir()
        check.write_text("def check(channel, creds):\n    return {'ok': True, 'data': {'bot_open_id': 'ou_bot', 'bot_name': 'x'}}\n", encoding="utf-8")
        # 故障注入：YB_TEST_KILL=config.json 是把 config.json 换进实例之后杀向导（同前面两个测试）；=rollback 是回滚把备份 rename 回去之后杀恢复脚本
        (site / "sitecustomize.py").write_text(
            "import os, signal\n"
            "_rename = os.rename\n"
            f"INST, MOVES, MODE = {str(self.inst)!r}, {str(moves)!r}, os.environ.get('YB_TEST_KILL')\n"
            "def rename(src, dst, *a, **k):\n"
            "    r = _rename(src, dst, *a, **k)\n"
            "    if os.sep + 'backup' + os.sep in str(src):   # 回滚是把备份 rename 回去\n"
            "        if MODE == 'rollback': os.kill(os.getpid(), signal.SIGKILL)\n"
            "    elif str(dst).startswith(INST + os.sep) and os.path.basename(dst) == MODE:\n"
            "        with open(MOVES, 'a') as f: f.write(dst + '\\n'); f.flush(); os.fsync(f.fileno())\n"
            "        os.kill(os.getpid(), signal.SIGKILL)\n"
            "    return r\n"
            "os.rename = rename\n", encoding="utf-8")
        env = dict(self.env, PYTHONPATH=str(site), YB_SETUP_IM_CHECK=f"{check}:check")
        def go(mode, name="新名字"):
            path = self.root / "answers.json"
            path.write_text(json.dumps(self.answers(name=name)), encoding="utf-8")
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "setup.py"), "--answers", str(path)], env=dict(env, YB_TEST_KILL=mode), capture_output=True, text=True, timeout=90)
        def recover():   # 服务单元的 ExecStartPre 那一行，原样起一个真进程
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "recover_install.py"), str(self.inst)], env=dict(env, YB_TEST_KILL="rollback"), capture_output=True, text=True, timeout=60)
        journal_file = self.inst / ".yb-setup-journal.json"
        self.assertEqual(go("config.json").returncode, -9)
        j = json.loads(journal_file.read_text(encoding="utf-8"))
        cfg = next(e for e in j["entries"] if e["final"] == str(self.inst / "config.json"))
        old = Path(cfg["bak"]).read_bytes()      # 备份就是换入之前的那份
        self.assertEqual(cfg["sha"], hashlib.sha256(old).hexdigest(), "换入前要记下原来那份的指纹")
        old = json.loads(old)["name"]
        first = recover()
        self.assertEqual(first.returncode, -9, first.stdout + first.stderr)
        self.assertTrue(journal_file.is_file(), "被杀之后换入日志该留着")
        self.assertFalse(os.path.lexists(cfg["bak"]), "回滚的第一次 rename 把 config.json 的备份用掉了")
        self.assertEqual(json.loads((self.inst / "config.json").read_text(encoding="utf-8"))["name"], old, "config.json 已经换回原来那份")
        for nth in (2, 3):
            with self.subTest(run=nth):
                again = recover()
                self.assertEqual((again.returncode, again.stderr), (0, ""), again.stdout)
                self.assertEqual(tree(self.inst, touched=False), before, f"第 {nth} 次回滚后实例没回到换入之前的样子")
                self.assertFalse(os.path.lexists(journal_file), "全部还原后换入日志该删掉")
        self.assertEqual(recover().returncode, 0)
        good = go("", name="再跑一次")
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertEqual(json.loads((self.inst / "config.json").read_text(encoding="utf-8"))["name"], "再跑一次")

    def test_second_install_on_a_locked_instance_refuses_and_touches_nothing(self):
        """另一个安装/升级正拿着实例目录本身的锁：向导不往下做，说清原因，实例一个字节不动。"""
        self.inst.mkdir()
        before = tree(self.inst)
        fd = os.open(self.inst, os.O_RDONLY)
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: self.skipTest("这个文件系统不支持 flock")
        self.addCleanup(os.close, fd)
        got = self.run_wizard(self.answers())
        self.assertFalse(got["ok"])
        self.assertIn("另一个安装/升级正在跑", self.err.getvalue())
        self.assertEqual(got["failed_step"], "generate")
        self.assertEqual(tree(self.inst), before, "被挡下的安装不该动实例")
        fcntl.flock(fd, fcntl.LOCK_UN)
        self.assertTrue(self.run_wizard(self.answers())["ok"], self.err.getvalue())

    def test_second_process_is_refused_while_a_child_holds_the_instance_lock(self):
        """两个真进程交错：子进程先拿着实例目录的锁（向导和 scaffold 锁的是同一把），这时另起的向导进程被拒：
        说清原因、退出码 1、实例一个字节不动，拿着锁的子进程不受打扰；子进程退出后同一条命令照常做完。"""
        self.inst.mkdir()
        before = tree(self.inst)
        holder, ready = self.root / "holder.py", self.root / "locked"
        holder.write_text(
            "import fcntl, os, sys, time\n"
            "fd = os.open(sys.argv[1], os.O_RDONLY)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "with open(sys.argv[2], 'w') as f: f.write(str(os.getpid()))\n"   # 拿到锁了才留记号
            "time.sleep(60)\n", encoding="utf-8")
        child = subprocess.Popen([sys.executable, str(holder), str(self.inst), str(ready)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (child.kill(), child.wait()))   # 只结束这里自己起的进程
        end = time.time() + 20
        while not ready.exists():
            if child.poll() is not None: self.skipTest("这个文件系统不支持 flock")
            if time.time() > end: self.fail("子进程 20 秒内没拿到锁")
            time.sleep(0.05)
        check = self.root / "check.py"
        check.write_text("def check(channel, creds):\n    return {'ok': True, 'data': {'bot_open_id': 'ou_bot', 'bot_name': 'x'}}\n", encoding="utf-8")
        path = self.root / "answers.json"
        path.write_text(json.dumps(self.answers()), encoding="utf-8")
        env = dict(self.env, YB_SETUP_IM_CHECK=f"{check}:check")
        def go():   # 另一个真进程：和子进程交错着跑的向导
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "setup.py"), "--answers", str(path)], env=env, capture_output=True, text=True, timeout=90)
        refused = go()
        out = refused.stdout + refused.stderr
        self.assertEqual(refused.returncode, 1, out)
        self.assertIn("另一个安装/升级正在跑：" + str(self.inst), out)
        self.assertIn("等它做完再来", out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(tree(self.inst), before, "被拒的向导不该动实例")
        self.assertIsNone(child.poll(), "拿着锁的子进程不该被打扰")
        child.kill(); child.wait()      # 子进程被杀，锁随进程放开
        done = go()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((self.inst / "yonty-bot.json").is_file())
        self.assertTrue(os.readlink(self.inst / "current").startswith("releases/"))

    def test_generated_files_name_the_instance_not_the_staging_copy(self):
        """实例是对着暂存副本生成的：服务文件、钩子命令、守则里写的得是实例目录，不能留着暂存目录的路径。"""
        self.assertTrue(self.run_wizard(self.answers(), scaffold_runner=None)["ok"], self.err.getvalue())
        text = "".join(p.read_text(encoding="utf-8") for p in self.inst.iterdir() if p.is_file() and not p.is_symlink()
                       and (p.suffix in (".service", ".timer", ".json", ".md")))
        self.assertNotIn(".yb-setup-", text)
        self.assertIn(str(self.inst), text)
        self.assertEqual([x for x in os.listdir(self.inst) if x.startswith(".yb-setup-")], [], "实例里留下了暂存目录")

    def test_eof_at_any_input_point_aborts_kindly_with_a_fixed_exit_code(self):
        """Ctrl-D（输入到头）落在任何一个输入点——主控、secret、实例目录、名字，或者某一步没过后的“回车重试”——都是友好中止：
        退出码固定 1，说清没改任何东西，不报“意外错误”，已有实例没被动，用户级的 lark-cli 配置从头到尾没被写。"""
        def run(nth, validator, scaffold=None):
            err, seen = io.StringIO(), []
            def typed(prompt):
                seen.append(prompt)
                if len(seen) == nth: raise EOFError()
                if "选主控智能体" in prompt: return ""
                if "连接哪个 IM" in prompt: return "feishu"
                if "实例目录" in prompt: return str(self.inst)
                if "App ID" in prompt: return "cli_eof"
                if "Secret" in prompt: return "eof-secret"
                if "主人 open_id" in prompt: return "ou_owner"
                if "机器人 open_id" in prompt: return "ou_bot"
                return ""
            rc = S.main([], out=io.StringIO(), err=err, env=dict(self.env), im_validator=validator, scaffold_runner=scaffold or self.scaffold,
                        input_func=typed, secret_func=typed)
            return rc, err.getvalue(), seen
        cf = self.home / ".lark-cli" / "config.json"
        lark_now = lambda: cf.read_bytes() if cf.exists() else None
        total = len(run(10 ** 6, self.validator)[2])     # 一路问完一共几个输入点
        self.assertEqual(total, 11, "交互式一路有几个输入点（语言、主控、IM、实例目录、App ID、Secret、名字、主人名字、工作目录、两个 open_id）")
        self.assertEqual(len(self.scaffold_calls), 1)
        built = tree(self.inst)                          # 问完建成的这个实例：之后每次中 abort 都不许动它
        lark_built = lark_now()
        for nth in range(1, total + 1):
            self.inst = self.root / f"eof-{nth}"         # 每次问的是一个新的实例目录
            calls = len(self.scaffold_calls)
            rc, text, seen = run(nth, self.validator)
            with self.subTest(nth=nth, prompt=seen[-1][:24]):
                self.assertEqual(len(seen), nth, "Ctrl-D 落在第几个输入点，就该在那里停下")
                self.assertEqual(rc, 1, "EOF 中止的退出码该固定是 1")
                self.assertIn("Ctrl-D", text)
                self.assertIn("没有改动任何东西", text)
                self.assertNotIn("意外错误", text)
                self.assertNotIn("Traceback", text)
                self.assertFalse(self.inst.exists(), "EOF 之后留下了实例")
                self.assertEqual((tree(self.root / "inst"), lark_now()), (built, lark_built), "EOF 之后已有的实例或 lark-cli 全局配置变了")
                self.assertEqual(len(self.scaffold_calls), calls, "EOF 之后不该走到生成")
        built_inst = self.root / "inst"   # 上面建成的实例：App ID 的缺省来自它自己的凭据文件（不再来自用户级的 lark-cli 配置）
        for word in ("选主控智能体", "App Secret"):
            def typed(prompt):
                if word in prompt: raise EOFError()
                if "实例目录" in prompt: return str(built_inst)
                return "" if "选主控智能体" not in prompt else ""
            wiz = S.Wizard(answers={}, interactive=True, input_func=typed, secret_func=typed, out=self.out, err=self.err,
                           env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
            got = wiz.run()
            self.assertEqual((got["ok"], got.get("aborted"), got.get("failed_step")), (False, "eof", None), word)
        # 某一步没过之后的“回车重试”上按 Ctrl-D
        # 生成这一步没过（已经回滚过）之后的“回车重试”上按 Ctrl-D：一样是没改任何东西
        self.inst = self.root / "eof-retry"
        rc, text, seen = run(total + 1, self.validator, scaffold=lambda inst, env: (1, "", "boom EOF-REASON"))
        self.assertIn("回车重试", seen[-1], f"第 {total + 1} 个输入点该是生成没过之后的重试提示")
        self.assertEqual(rc, 1)
        self.assertIn("EOF-REASON", text)
        self.assertIn("没有改动任何东西", text)
        self.assertNotIn("意外错误", text)
        self.assertFalse(self.inst.exists(), "回滚之后 Ctrl-D，实例目录不该留下")
        self.assertEqual([x for x in os.listdir(self.root) if "eof-retry" in x], [], "暂存目录没撤掉")

    def test_existing_instance_whose_parent_is_not_writable_is_still_regenerated(self):
        """已有实例自己能写、它的上级目录不能写（上级只读，或者实例是挂载点）：实例旁边建不出暂存目录，退而把暂存放进实例里面，
        照样生成，做完实例里不留下暂存目录。（以 root 跑时上级目录照样能写，走的是旁边那一路，这条测试同样该过。）"""
        ro = self.root / "ro"
        inst = ro / "inst"
        self.inst = inst
        self.assertTrue(self.run_wizard(self.answers(instance_dir=str(inst)), scaffold_runner=None)["ok"], self.err.getvalue())
        os.chmod(ro, 0o500)
        try:
            got = self.run_wizard(self.answers(instance_dir=str(inst), name="上级只读"), scaffold_runner=None)
            self.assertTrue(got["ok"], self.err.getvalue())
            self.assertEqual(json.loads((inst / "config.json").read_text(encoding="utf-8"))["name"], "上级只读")
            self.assertTrue((inst / "yonty-bot.json").is_file())
            self.assertEqual([x for x in os.listdir(ro) if x != "inst"], [], "上级目录里不该留下东西")
            self.assertEqual([x for x in os.listdir(inst) if x.startswith(".yb-setup-")], [], "实例里的暂存目录没撤掉")
        finally:
            os.chmod(ro, 0o700)     # tearDown 要删这个临时目录

    def test_wecom_credentials_are_0600_and_unchanged_secret_is_not_rewritten(self):
        writes = []
        real_write = S.wfpath.write_atomic_under   # 凭据走 wfpath 的逐级助手写（第十一轮起），从入口看传进去的权限
        def watching_write(root, path, text, mode=None):
            writes.append((str(path), mode))
            return real_write(root, path, text, mode=mode)
        S.wfpath.write_atomic_under = watching_write
        try:
            answers = self.answers(im="wecom", app_id="", app_secret="", bot_id="bot-1", bot_secret="wecom-secret-1", owner_userid="owner1")
            got = self.run_wizard(answers)
            self.assertTrue(got["ok"], self.err.getvalue())
            cred = self.inst / "state" / "wecom-credentials.json"
            self.assertEqual(stat.S_IMODE(cred.stat().st_mode), 0o600)
            self.assertEqual(json.loads(cred.read_text(encoding="utf-8"))["secret"], "wecom-secret-1")
            cred_writes = [x for x in writes if x[0].endswith("wecom-credentials.json")]
            self.assertEqual(len(cred_writes), 1)
            self.assertEqual(cred_writes[0][1], 0o600, "凭据必须一创建就是 0600，不能先 0644 再 chmod")
            cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["channels"]["wecom"]["credentials"], str(cred))
            writes.clear()
            again = dict(answers)
            again.pop("bot_secret")   # 重跑不给 secret：从实例原凭据取缺省，不提示、不重写
            got2 = self.run_wizard(again)
            self.assertTrue(got2["ok"], self.err.getvalue())
            self.assertFalse([x for x in writes if x[0].endswith("wecom-credentials.json")], "secret 没改时不许重写凭据文件")
        finally:
            S.wfpath.write_atomic_under = real_write
        self.assertNotIn("wecom-secret-1", self.out.getvalue() + self.err.getvalue())


    def test_ctrl_c_during_scaffold_rolls_back_half_instance(self):
        def interrupting_scaffold(inst, env):
            Path(inst, "half").write_text("x", encoding="utf-8")
            raise KeyboardInterrupt()
        got = self.run_wizard(scaffold_runner=interrupting_scaffold)
        self.assertFalse(got["ok"])
        self.assertEqual(got["aborted"], "keyboard")
        self.assertFalse((self.inst / "half").exists())
        self.assertFalse((self.inst / "config.json").exists())


    def test_interactive_failure_retries_same_step_and_completes(self):
        count = {"validate": 0, "detect": 0}
        def flaky(channel, creds, context):
            count["validate"] += 1
            return {"ok": count["validate"] > 1, "message": "first failure", "data": {"bot_open_id": "ou_bot"}}
        def visible(prompt):
            if "连接哪个 IM" in prompt: return "feishu"
            if "App ID" in prompt: return "cli_interactive"
            if "实例目录" in prompt: return str(self.inst)
            if "主人 open_id" in prompt: return "ou_owner"
            if "机器人 open_id" in prompt: return "ou_bot"
            return ""
        def hidden(prompt):
            return "interactive-secret"
        wiz = S.Wizard(answers={}, interactive=True, input_func=visible, secret_func=hidden, out=self.out, err=self.err,
                       env=dict(self.env), im_validator=flaky, scaffold_runner=self.scaffold)
        got = wiz.run()
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertEqual(count["validate"], 2)
        self.assertEqual(len(self.scaffold_calls), 1)
        self.assertNotIn("interactive-secret", self.out.getvalue() + self.err.getvalue())

    def test_interactive_secret_uses_hidden_input(self):
        prompts, secret_prompts = [], []
        vals = iter(["feishu", str(self.inst), "cli_hidden"])
        def visible(prompt):
            prompts.append(prompt)
            return next(vals)
        def hidden(prompt):
            secret_prompts.append(prompt)
            return "hidden-secret"
        wiz = S.Wizard(answers={}, interactive=True, input_func=visible, secret_func=hidden, out=self.out, err=self.err,
                       env=dict(self.env), im_validator=self.validator)
        wiz.lang = "zh"
        wiz.step_im()
        self.assertTrue(secret_prompts)
        self.assertFalse(any("Secret" in x or "secret" in x for x in prompts), "secret 必须走 getpass，不走普通 input")
        wiz.close()

    def test_rerun_unchanged_config_is_not_rewritten(self):
        writes = []
        real = S.fsio.patch_json
        def watching_write_json(path, updates):
            writes.append(str(path))
            return real(path, updates)
        answers = self.answers()
        self.assertTrue(self.run_wizard(answers)["ok"], self.err.getvalue())
        S.fsio.patch_json = watching_write_json
        try:
            self.assertTrue(self.run_wizard(answers)["ok"], self.err.getvalue())
        finally:
            S.fsio.patch_json = real
        self.assertNotIn(str(self.inst / "config.json"), writes)


    def test_answers_accept_step_and_credentials_nesting(self):
        nested = {
            "steps": {
                "language": {"language": "zh"},
                "controller": {"agent": "claude"},
                "im": {"channel": "feishu", "credentials": {"app_id": "cli_test", "app_secret": "feishu-secret-1"}},
                "generate": {"instance_dir": str(self.inst), "workdir": str(self.work), "name": "测试助手", "owner_name": "主人", "owner_open_id": "ou_owner"},
            }
        }
        got = self.run_wizard(nested)
        self.assertTrue(got["ok"], self.err.getvalue())
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["language"], "zh")

    def test_answers_can_be_file_or_json_text(self):
        p = self.root / "answers.json"
        p.write_text(json.dumps(self.answers(), ensure_ascii=False), encoding="utf-8")
        self.assertEqual(S.load_answers(str(p))["app_id"], "cli_test")
        self.assertEqual(S.load_answers(json.dumps({"language": "en"}))["language"], "en")

    # ---- 登录判定：按各家 auth status 的实际输出，JSON 优先、文本兜底；认不出说“看不出”，不说“没登录” ----
    def auth_rows(self, **replies):
        """五家都装上（假的 <程序>，按 <程序>.auth 文件的内容回答 auth status，别的子命令都成功），跑一次发现，返回 登记名 -> 这一行。"""
        body = "#!%s\nimport os, sys\nfrom pathlib import Path\np = Path(sys.argv[0]).with_suffix('.auth')\n" \
               "if sys.argv[1:] == ['auth', 'status']:\n    sys.stdout.write(p.read_text(encoding='utf-8') if p.exists() else ''); sys.exit(0)\n" \
               "if sys.argv[1:] == ['models']:\n    sys.stdout.write('gemini-a\\tGemini A\\n'); sys.exit(0)\n" \
               "if sys.argv[1:] == ['models', 'list']:\n    sys.stdout.write('Available models (1 families)\\n\\nSWE-2.1 (swe-2.1)\\n  swe-2-1-max   SWE-2.1 Max  [262K context, Free]\\n'); sys.exit(0)\nsys.exit(0)\n"
        for name in ("claude", "zcode", "agy", "pi", "devin"):
            exe(self.bin / name, body % sys.executable)
            (self.bin / f"{name}.auth").write_text(replies.get(name, ""), encoding="utf-8")
        wiz = S.Wizard(answers={}, interactive=False, out=self.out, err=self.err, env=dict(self.env))
        try: return {r["name"]: r for r in wiz.detect_agents()}
        finally: wiz.close()

    def test_claude_code_json_login_counts_as_logged_in(self):
        """真机：claude auth status 给 JSON（loggedIn: true）。向导要认成已登录、选得上当主控；loggedIn: false 才是没登录。"""
        rows = self.auth_rows(claude=CLAUDE_JSON_YES)
        self.assertEqual((rows["claude"]["login"], rows["claude"]["usable"]), (True, True), json.dumps(rows["claude"], ensure_ascii=False))
        exe(self.bin / "claude", CLAUDE_JSON % sys.executable)
        (self.bin / "claude.auth").write_text(CLAUDE_JSON_YES, encoding="utf-8")
        got = self.run_wizard()
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertEqual(got["controller"]["agent"], "claude")
        rows = self.auth_rows(claude=CLAUDE_JSON_NO)
        self.assertEqual((rows["claude"]["login"], rows["claude"]["usable"]), (False, False))
        self.assertIn("没登录", rows["claude"]["why"])

    def test_login_verdict_covers_all_five_families(self):
        """五家过一遍：JSON 布尔键、首行 Logged in / Not logged in 这些实际写法都认；pi、zcode 没有自动发现，登录了也只报状态。"""
        yes = {"claude": '{"loggedIn": true}', "zcode": '{"loggedIn": true, "email": "o@example.invalid"}', "agy": "Logged in as owner@google.example.invalid\n",
               "pi": "Signed in to provider", "devin": "Logged in as someone@example.com\n"}
        rows = self.auth_rows(**yes)
        self.assertEqual({n: r["login"] for n, r in rows.items()}, {n: True for n in yes})
        self.assertEqual(sorted(n for n, r in rows.items() if r["usable"]), ["agy", "claude", "devin"], "claude、agy、devin 登录了就能用；pi、zcode 要先写配置")
        no = {"claude": '{"loggedIn": false, "authMethod": "NONE"}', "zcode": "Not logged in, run zcode auth login", "agy": "Not logged in\n",
              "pi": "not signed in", "devin": "Not logged in. Run devin auth login\n"}
        rows = self.auth_rows(**no)
        self.assertEqual({n: r["login"] for n, r in rows.items()}, {n: False for n in no})
        self.assertTrue(all("没登录" in r["why"] for r in rows.values()), json.dumps(rows, ensure_ascii=False))

    def test_unrecognised_login_output_is_reported_as_unknown_not_logged_out(self):
        """输出格式认不出（JSON 里没有登录的键、首行也不是约定写法）：说“看不出登录状态”，不说“没登录”，也不叫人去登录。"""
        for reply in ('account: owner@example.invalid (prod)\n', '{"ok": false, "error": "boom"}\n', 'unknown command "auth" for "zcode"\n', ''):
            with self.subTest(reply=reply):
                self.out, self.err = io.StringIO(), io.StringIO()
                rows = self.auth_rows(claude=reply)
                self.assertIsNone(rows["claude"]["login"])
                self.assertFalse(rows["claude"]["usable"])
                self.assertIn("看不出登录状态", rows["claude"]["why"], rows["claude"]["why"])
                self.assertNotIn("没登录", rows["claude"]["why"])
                wiz = S.Wizard(answers=self.answers(agent="claude"), interactive=False, out=self.out, err=self.err, env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
                try: wiz.step_detect()
                finally: wiz.close()
                self.assertNotIn("claude auth login", self.out.getvalue() + self.err.getvalue(), "看不出登录状态时不叫人去登录")
        # 认不出时 agy 靠模型清单佐证：清单列得出来就算能用
        rows = self.auth_rows(agy='{"user": "owner@google.example.invalid"}\n')
        self.assertEqual((rows["agy"]["login"], rows["agy"]["usable"]), (None, True))

    def test_program_that_cannot_start_is_reported_with_its_reason(self):
        """探测程序起不来（没有执行权限、解释器不在、一起就报错退出）：这一行写“<程序> 起不来：原因”，选不上；
        不说“看不出登录状态”（那是回答认不出才说的），不说“没登录”，也不叫人去登录。"""
        self.auth_rows()
        real = self.bin / "claude"
        for how, body, mode, want in (("noexec", None, 0o644, "没有执行权限"), ("badinterp", "#!/nonexistent/python3\n", 0o755, "找不到程序"),
                                      ("crash", f"#!{sys.executable}\nimport sys\nsys.stderr.write('boom: libnode.so missing'); sys.exit(3)\n", 0o755, "报错退出（退出码 3）")):
            with self.subTest(how=how):
                if body is not None: real.write_text(body, encoding="utf-8")
                real.chmod(mode)
                self.out, self.err = io.StringIO(), io.StringIO()
                wiz = S.Wizard(answers={}, interactive=False, out=self.out, err=self.err, env=dict(self.env))
                try: rows = {r["name"]: r for r in wiz.detect_agents()}
                finally: wiz.close()
                self.assertEqual((rows["claude"]["login"], rows["claude"]["usable"]), (None, False), json.dumps(rows["claude"], ensure_ascii=False))
                self.assertIn("claude 起不来：", rows["claude"]["why"]); self.assertIn(want, rows["claude"]["why"])
                self.assertNotIn("看不出登录状态", rows["claude"]["why"]); self.assertNotIn("没登录", rows["claude"]["why"])
                real.chmod(0o755)

    # ---- 飞书的应用配置：写进实例自己的 lark-cli 目录，用户级的 ~/.lark-cli 不读不写 ----
    def bare_wizard(self, **kw):
        """不注入假 IM 校验的向导（照真规矩起 PATH 上的假 lark-cli）。"""
        wiz = S.Wizard(answers={"language": "zh"}, interactive=False, out=self.out, err=self.err, env=dict(self.env, **kw.pop("extra_env", {})))
        self.addCleanup(wiz.close)
        return wiz

    def test_feishu_config_is_written_inside_the_instance_never_in_the_home_directory(self):
        """飞书应用配置写进实例自己的 lark-cli 目录（state/lark-cli/，用 LARKSUITE_CLI_CONFIG_DIR、LARKSUITE_CLI_DATA_DIR 指过去），
        用户级的 ~/.lark-cli 一个字节不动；应用密钥经标准输入给，不进命令行；配置文件 0600；主人登录态也从实例这份里读。"""
        os.makedirs(self.inst / "state")
        wiz = self.bare_wizard()
        got = wiz.configure_feishu({"app_id": "cli_inst", "app_secret": "inst-secret-1"}, str(self.inst))
        init = [c for c in self.calls() if c["cmd"] == "lark-cli" and c["args"][:2] == ["config", "init"]]
        self.assertEqual(len(init), 1, self.calls())
        d = os.path.join(str(self.inst), "state", "lark-cli")
        self.assertEqual((init[0]["env"]["LARKSUITE_CLI_CONFIG_DIR"], init[0]["env"]["LARKSUITE_CLI_DATA_DIR"]), (os.path.join(d, "config"), os.path.join(d, "data")))
        self.assertNotIn("inst-secret-1", init[0]["args"], "密钥不许进命令行")
        cf = Path(d, "config", "config.json")
        self.assertEqual(json.loads(cf.read_text(encoding="utf-8")), {"appId": "cli_inst", "appSecret": "inst-secret-1"})
        self.assertEqual(stat.S_IMODE(cf.stat().st_mode), 0o600)
        self.assertFalse((self.home / ".lark-cli").exists(), "用户级的 ~/.lark-cli 不许被写")
        self.assertEqual(got["owner_open_id"], "ou_owner")
        status = [c for c in self.calls() if c["cmd"] == "lark-cli" and c["args"][:2] == ["auth", "status"]]
        self.assertTrue(status and all(c["env"]["LARKSUITE_CLI_CONFIG_DIR"] == os.path.join(d, "config") for c in status), "读主人登录态也要带上实例自己的配置目录")
        self.assertNotIn("inst-secret-1", self.out.getvalue() + self.err.getvalue() + json.dumps(self.calls()))

    def test_home_lark_cli_config_of_other_apps_is_left_alone_when_generate_fails(self):
        """用户本机的 ~/.lark-cli 可能正给别的应用用着：向导写不进实例自己的配置而失败时，它原样留着，不用改、不用恢复。"""
        other = self.home / ".lark-cli" / "config.json"
        other.parent.mkdir(parents=True)
        other.write_text('{"appId": "cli_someone_else", "appSecret": "theirs"}', encoding="utf-8")
        os.makedirs(self.inst / "state")
        wiz = self.bare_wizard(extra_env={"FAIL_INIT": "1"})
        with self.assertRaises(S.StepFailure):
            wiz.configure_feishu({"app_id": "cli_inst", "app_secret": "inst-secret-1"}, str(self.inst))
        self.assertEqual(other.read_text(encoding="utf-8"), '{"appId": "cli_someone_else", "appSecret": "theirs"}')
        self.assertNotIn("theirs", self.out.getvalue() + self.err.getvalue())

    def test_rerun_with_the_same_secret_does_not_rewrite_the_instance_lark_config(self):
        """重跑沿用原 secret（实例凭据文件里那一份）时不许再写 lark-cli 配置；不填 secret 时什么都不写。"""
        os.makedirs(self.inst / "state")
        wiz = self.bare_wizard()
        wiz.configure_feishu({"app_id": "cli_inst", "app_secret": "inst-secret-1"}, str(self.inst))
        before = len(self.calls())
        wiz.configure_feishu({"app_id": "cli_inst", "app_secret": "inst-secret-1", "secret_reused": True}, str(self.inst))
        wiz.configure_feishu({"app_id": "cli_inst"}, str(self.inst))
        self.assertFalse(any(c["cmd"] == "lark-cli" and c["args"][:2] == ["config", "init"] for c in self.calls()[before:]), self.calls()[before:])

    def test_injected_im_checker_never_calls_lark_cli(self):
        """注入了假 IM 校验（im_validator 参数、YB_SETUP_IM_CHECK、validate_im 替身这些测试开关）：凭据由它验，向导从头到尾不起 lark-cli，
        生成这一步也不触达真 IM 的接口；实例里不建 lark-cli 配置，用户级的 ~/.lark-cli 更不动。"""
        answers = self.answers(owner_open_id="ou_owner")
        self.assertTrue(self.run_wizard(answers)["ok"], self.err.getvalue())
        self.assertTrue(self.run_wizard(answers)["ok"], self.err.getvalue())   # 再跑一遍
        self.assertEqual([c for c in self.calls() if c["cmd"] == "lark-cli"], [])
        self.assertFalse((self.inst / "state" / "lark-cli").exists())
        self.assertFalse((self.home / ".lark-cli").exists())
        fake = self.root / "fake_im.py"
        fake.write_text("def check(im, creds):\n    return True, ''\n", encoding="utf-8")
        with mock.patch.object(S, "validate_im", lambda ch, creds, ctx: True):
            self.assertTrue(S.Wizard(answers={}, interactive=False, env=dict(self.env)).im_injected())
            self.assertTrue(S.Wizard(answers={}, interactive=False, env=dict(self.env, YB_SETUP_IM_CHECK=f"{fake}:check")).im_injected())
        self.assertFalse(S.Wizard(answers={}, interactive=False, env=dict(self.env)).im_injected(), "没注入就是真规矩")

    def test_failed_rerun_restores_existing_config_bytes(self):
        answers = self.answers()
        self.assertTrue(self.run_wizard(answers)["ok"], self.err.getvalue())
        cfg = self.inst / "config.json"
        meta = self.inst / "yonty-bot.json"
        meta.write_text('{"release": "old"}\n', encoding="utf-8")
        before, meta_before = cfg.read_bytes(), meta.read_bytes()
        def bad_scaffold(inst, env):
            Path(inst, "half").write_text("x", encoding="utf-8")
            Path(inst, "yonty-bot.json").write_text('{"release": "new"}\n', encoding="utf-8")
            return 1, "", "boom"
        changed = dict(answers, name="改名后")
        got = self.run_wizard(changed, scaffold_runner=bad_scaffold)
        self.assertFalse(got["ok"])
        self.assertEqual(cfg.read_bytes(), before, "M2：已有实例生成失败时 config.json 必须回到原内容")
        self.assertEqual(meta.read_bytes(), meta_before, "生成失败时 current 对应的生成记录也必须回到原内容")
        self.assertFalse((self.inst / "half").exists())
        self.assertNotIn("Traceback", self.err.getvalue())

    def test_failed_channel_switch_removes_new_channel_keys_and_restores_config_bytes(self):
        answers = self.answers()
        self.assertTrue(self.run_wizard(answers)["ok"], self.err.getvalue())
        cfg = self.inst / "config.json"
        before = cfg.read_bytes()
        def bad_scaffold(inst, env):
            Path(inst, "half").write_text("x", encoding="utf-8")
            return 1, "", "boom"
        changed = self.answers(im="wecom", bot_id="bot-1", bot_secret="wecom-secret-1", owner_userid="owner1")
        got = self.run_wizard(changed, scaffold_runner=bad_scaffold)
        self.assertFalse(got["ok"])
        self.assertEqual(cfg.read_bytes(), before, "换渠道生成失败时，新渠道加进 config.json 的键也必须撤掉")
        self.assertFalse((self.inst / "state" / "wecom-credentials.json").exists())

    def test_interactive_feishu_with_an_injected_checker_writes_no_lark_config_at_all(self):
        """交互式飞书、注入了假 IM 校验：从第一问到最后一路问下来、生成前后，用户机器上的 lark-cli 配置（用户级的 ~/.lark-cli）都没被碰，
        实例里也不建 lark-cli 配置。"""
        cf = self.home / ".lark-cli" / "config.json"
        asked, written_at_scaffold = [], []

        def visible(prompt):
            if "实例目录" in prompt: return str(self.inst)
            if "App ID" in prompt: return "cli_late"
            if "主人 open_id" in prompt: return "ou_owner"
            asked.append((prompt, cf.exists()))
            return ""

        def scaffold(inst, env):
            written_at_scaffold.append(cf.exists())
            Path(inst, "scaffolded").write_text("yes", encoding="utf-8")
            return 0, "", ""

        wiz = S.Wizard(answers={}, interactive=True, input_func=visible, secret_func=lambda prompt: "late-secret", out=self.out, err=self.err,
                       env=dict(self.env), im_validator=self.validator, scaffold_runner=scaffold)
        got = wiz.run()
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertTrue(any("机器人 open_id" in p for p, _ in asked), "该一路问到最后一问：\n" + "\n".join(p for p, _ in asked))
        self.assertEqual([p for p, written in asked if written], [], "问答中途用户机器上的 lark-cli 配置就被碰了")
        self.assertEqual(written_at_scaffold, [False], "生成的时候用户机器上的 lark-cli 配置也被碰了")
        self.assertFalse(cf.parent.exists(), "用户级的 .lark-cli 不许留下")
        self.assertFalse((self.inst / "state" / "lark-cli").exists())
        self.assertNotIn("late-secret", self.out.getvalue() + self.err.getvalue())

    def test_failed_rerun_restores_the_current_symlink(self):
        """已有实例生成失败时 current 要回到原样（M16）：scaffold 已经把它掰到新 release 的，回滚掰回原 release、撤掉新 release；
        原来就没有 current 的，回滚撤掉它。"""
        self.assertTrue(self.run_wizard(self.answers())["ok"], self.err.getvalue())

        def switching_scaffold(inst, env):
            Path(inst, "releases", "newrel").mkdir(parents=True, exist_ok=True)
            tmp = Path(inst, "current.tmp")
            tmp.symlink_to("releases/newrel")
            os.replace(tmp, Path(inst, "current"))
            return 1, "", "boom"

        old = self.inst / "releases" / "oldrel"
        old.mkdir(parents=True)
        os.symlink("releases/oldrel", self.inst / "current")
        got = self.run_wizard(self.answers(name="改名后"), scaffold_runner=switching_scaffold)
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "generate")
        self.assertEqual(os.readlink(self.inst / "current"), "releases/oldrel", "M16：生成失败后 current 必须掰回原 release")
        self.assertFalse((self.inst / "releases" / "newrel").exists(), "这次新建的 release 要撤掉")
        self.assertTrue(old.is_dir(), "原来的 release 不许动")

        os.unlink(self.inst / "current")
        got = self.run_wizard(self.answers(name="改名后"), scaffold_runner=switching_scaffold)
        self.assertFalse(got["ok"])
        self.assertFalse(os.path.lexists(self.inst / "current"), "原来没有 current 的，回滚后也不能留下")
        self.assertFalse((self.inst / "releases" / "newrel").exists())

    def test_answers_reject_null_and_numbers_for_known_keys(self):
        for key, val in (("name", None), ("instance_dir", 123), ("owner_open_id", 7)):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, key if key != "instance_dir" else "instance"):
                    self.run_wizard(self.answers(**{key: val}))

    def test_instance_inside_source_checkout_is_rejected(self):
        inside = Path(S.ROOT) / "_tmp_instance_reject"
        got = self.run_wizard(self.answers(instance_dir=str(inside)))
        self.assertFalse(got["ok"])
        self.assertIn("源码检出", self.err.getvalue())
        self.assertFalse(inside.exists())

    def test_answers_reject_wrong_shapes_under_structural_keys(self):
        """结构键（instance、im、steps、credentials）下给成字典、列表等不该有的形状：算类型错、点名那个键，不把整个值当成一条答案
        （以前 "instance": {"a": 1} 会建出一个名字就叫 {'a': 1} 的实例，"instance": ["x"] 会建出一个叫 x 的）。"""
        for key, val, named in (("instance", {"a": 1}, "instance"), ("instance", ["x"], "instance"), ("instance", {"dir": 5}, "dir"),
                                ("im", {"b": 2}, "im"), ("im", ["feishu"], "im"),
                                ("steps", {"x": 1}, "steps"), ("steps", ["x"], "steps"), ("steps", {"generate": "x"}, "generate"),
                                ("credentials", {"zzz": 1}, "credentials"), ("credentials", ["x"], "credentials"),
                                ("steps", {"im": {"credentials": {"zzz": 1}}}, "credentials")):
            with self.subTest(key=key, val=val):
                with self.assertRaisesRegex(ValueError, named): self.run_wizard(self.answers(**{key: val}))
        self.assertFalse(self.scaffold_calls)
        err, play = io.StringIO(), self.root / "play"
        play.mkdir()
        inline = self.answers(instance={"a": 1})
        inline.pop("app_secret")        # 行内 JSON 本来就不收 secret（另一条测试管）
        cwd = os.getcwd()
        os.chdir(play)
        try:
            with contextlib.redirect_stderr(err):
                rc = S.main(["--answers", json.dumps(inline)], out=self.out, err=self.err, env=dict(self.env),
                            im_validator=self.validator, scaffold_runner=self.scaffold)
        finally:
            os.chdir(cwd)
        self.assertEqual(rc, 2, err.getvalue() + self.err.getvalue())
        self.assertIn("instance", err.getvalue())
        self.assertEqual(os.listdir(play), [], "类型错的答案不该往下建实例")

    def test_answers_type_check_follows_the_declared_shape(self):
        """类型校验按形状表走，不猜像不像答案容器：答案键下面再套字典，哪怕字典里的键向导也认得，也算类型错并点名这个键
        （instance={"instance_dir": {"instance_dir": "x"}} 曾建出名叫 {"instance_dir": "x"} 的实例）；容器键下面只收答案对象。"""
        for key, val, named in (("instance", {"instance_dir": {"instance_dir": "x"}}, "instance_dir"),
                                ("instance_dir", {"instance_dir": "x"}, "instance_dir"),
                                ("steps", {"generate": {"name": {"name": "x"}}}, "name"),
                                ("credentials", {"app_secret": {"app_secret": "x"}}, "app_secret"),
                                ("im", {"channel": {"channel": "feishu"}}, "channel"),
                                ("feishu", {"app_id": {"app_id": "x"}}, "app_id"),
                                ("generate", {"instance_dir": "x", "name": ["ok", 5]}, "name"),
                                ("generate", {"add_dirs": ["~/x", 5]}, "add_dirs"),
                                ("generate", {"search_roots": [{"root": "~/x", "exclude": "**/private/**"}]}, "search_roots"),
                                ("generate", {"search_roots": [{"exclude": []}]}, "search_roots"),
                                ("generate", "x", "generate"), ("credentials", "x", "credentials"), ("feishu", "x", "feishu"),
                                ("api_base", {"url": "https://example.invalid"}, "api_base"), ("api_base", 5, "api_base"),
                                ("steps", {"generate": {"instance": ["x"]}}, "instance")):
            with self.subTest(key=key, val=val):
                with self.assertRaisesRegex(ValueError, named): self.run_wizard(self.answers(**{key: val}))
        for raw in ([1], "x", 1.5, True):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "object"):
                    S.Wizard(answers=raw, interactive=False, env=dict(self.env), im_validator=self.validator)
        self.assertFalse(self.scaffold_calls)
        err, play = io.StringIO(), self.root / "play"
        play.mkdir()
        inline = self.answers(instance={"instance_dir": {"instance_dir": "x"}})
        inline.pop("app_secret")
        cwd = os.getcwd()
        os.chdir(play)
        try:
            with contextlib.redirect_stderr(err):
                rc = S.main(["--answers", json.dumps(inline)], out=self.out, err=self.err, env=dict(self.env),
                            im_validator=self.validator, scaffold_runner=self.scaffold)
        finally:
            os.chdir(cwd)
        self.assertEqual(rc, 2, err.getvalue() + self.err.getvalue())
        self.assertIn("instance_dir", err.getvalue())
        self.assertEqual(os.listdir(play), [], "自嵌套的答案不该往下建实例")

    def test_stdin_answers_that_are_not_an_object_are_refused(self):
        """--answers - 从 stdin 收到 null、数组、字符串：和文件、行内 JSON 一样算类型错，退出码 2、说清拿到的是什么，不往下跑。"""
        for text, kind in (("null", "null"), ("[1]", "array"), ('"x"', "string")):
            with self.subTest(text=text):
                err = io.StringIO()
                old = sys.stdin
                sys.stdin = io.StringIO(text)
                try:
                    with contextlib.redirect_stderr(err):
                        rc = S.main(["--answers", "-"], out=io.StringIO(), err=io.StringIO(), env=dict(self.env),
                                    im_validator=self.validator, scaffold_runner=self.scaffold)
                finally:
                    sys.stdin = old
                self.assertEqual(rc, 2, err.getvalue())
                self.assertIn(kind, err.getvalue())
        self.assertFalse(self.scaffold_calls)
        self.assertFalse(self.inst.exists())

    def test_answer_box_is_never_used_as_the_answer(self):
        """只装着别的键的答案对象不会被整份当成答案：根上的 instance 对象里没有现成的 instance_dir 时按缺省目录走，
        不建出名字就是整个字典的实例；里面再嵌一层 instance 对象的也一样。"""
        play = self.root / "play"
        play.mkdir()
        cwd = os.getcwd()
        try:
            for instance in ({"app_id": "cli_other"}, {"instance": {"instance_dir": str(self.inst)}}):
                with self.subTest(instance=instance):
                    os.chdir(play)
                    answers = self.answers(instance=instance)
                    answers.pop("instance_dir")
                    got = self.run_wizard(answers)
                    self.assertEqual(got.get("instance_dir"), str(self.home / "work" / "mybot"), "答案对象被整份当成了实例目录")
                    self.assertEqual(os.listdir(play), [])
        finally:
            os.chdir(cwd)

    def test_inline_answers_with_a_secret_are_refused(self):
        """--answers 直接给一段 JSON（它会进进程参数）时带了 secret：拒收，退出码 2，不建实例。"""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = S.main(["--answers", json.dumps(self.answers())], out=self.out, err=self.err, env=dict(self.env),
                        im_validator=self.validator, scaffold_runner=self.scaffold)
        self.assertEqual(rc, 2, "行内 JSON 带上 secret 必须拒收")
        self.assertIn("secret", err.getvalue())
        self.assertFalse(self.inst.exists())
        self.assertFalse(self.scaffold_calls)

    def test_error_output_masks_every_form_of_every_secret(self):
        """校验器把 secret 写进原因时：先错的 secret 是后一个的前缀，也要整串遮住（长的先遮）；JSON 转义、正则转义后的写法一样遮掉；原因的其余部分照常说。"""
        s1, rx = "acc-feishu-Zx9Qw4Ke7Lp2", 'acc-[a.b*c(d)?+^${}|]\\wX"\'é'
        s2 = s1 + "Vb6N"
        shown = [s1, json.dumps(s2)[1:-1], json.dumps(rx, ensure_ascii=False)[1:-1], json.dumps(rx)[1:-1], re.escape(rx)]
        calls = []

        def echoing(channel, creds, context):
            calls.append(creds.get("app_secret"))
            return {"ok": False, "message": "IM said no (" + shown[len(calls) - 1] + ") ACC-REASON-7f3a"}

        got = self.run_wizard(self.answers(app_secret=[s1, s2, rx, rx, rx]), im_validator=echoing)
        self.assertFalse(got["ok"])
        self.assertEqual(got["failed_step"], "im")
        self.assertEqual(len(calls), len(shown))
        text = self.out.getvalue() + self.err.getvalue()
        self.assertEqual(re.findall(r"IM said no \((.*?)\) ACC-REASON", text), ["******"] * len(shown))
        for form in shown + [s2, rx, "******" + s2[len(s1):]]:
            self.assertNotIn(form, text, "输出里露出了 secret 的一种写法")

    def test_interactive_typed_secret_is_masked_in_error_output(self):
        """交互式录入的 secret 也要登记遮挡：校验器把它写进原因时，输出里一个字都不能出现（飞书、企微各一遍）。"""
        for im, ident, rest in (("feishu", "cli_typed", {"主人 open_id": "ou_owner", "机器人 open_id": "ou_bot"}), ("wecom", "bot-9", {"userid": "owner1"})):
            with self.subTest(im=im):
                wrong, right = "typed-wrong-" + im, "typed-right-" + im
                typed = iter([wrong, right])

                def validator(channel, creds, context, im=im, right=right):
                    sec = creds.get("app_secret") if im == "feishu" else creds.get("bot_secret")
                    if sec == right: return {"ok": True, "data": {"bot_open_id": "ou_bot"}}
                    return {"ok": False, "message": "IM said no (" + str(sec) + ") ACC-REASON-7f3a"}

                def visible(prompt, im=im, ident=ident, rest=rest):
                    if "连接哪个 IM" in prompt: return im
                    if "App ID" in prompt or "Bot ID" in prompt: return ident
                    if "实例目录" in prompt: return str(self.inst)
                    return next((v for k, v in rest.items() if k in prompt), "")

                def hidden(prompt):
                    return next(typed)

                wiz = S.Wizard(answers={}, interactive=True, input_func=visible, secret_func=hidden, out=self.out, err=self.err,
                               env=dict(self.env), im_validator=validator, scaffold_runner=self.scaffold)
                got = wiz.run()
                self.assertTrue(got["ok"], self.err.getvalue())
                self.assertEqual(got["im"]["channel"], im)
                text = self.out.getvalue() + self.err.getvalue()
                self.assertIn("ACC-REASON-7f3a", text, "原因的其余部分该照常说")
                self.assertNotIn(wrong, text, "交互式录入的 secret 被校验器写进原因时必须遮掉")
                self.assertNotIn(right, text)

    def test_explicit_language_wins_over_the_instance_value(self):
        """答案里明说了 language 就用它，不被实例现值盖掉；没说才沿用现值。"""
        self.assertTrue(self.run_wizard(self.answers())["ok"], self.err.getvalue())
        got = self.run_wizard(self.answers(language="en"))
        self.assertTrue(got["ok"], self.err.getvalue())
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((got["language"], cfg["language"]), ("en", "en"), "明说的 language 被实例现值盖掉了")
        self.assertIn("Setup wizard complete.", self.out.getvalue())

    def test_interactive_rerun_keeps_the_instance_language_by_pressing_enter(self):
        """实例放在自定义目录、语言和系统 locale 不同：交互式重跑在语言提示上回车，语言仍是实例现值。"""
        self.assertTrue(self.run_wizard(self.answers(language="en"))["ok"], self.err.getvalue())
        prompts = []

        def typed(prompt):
            prompts.append(prompt)
            if len(prompts) > 40: raise EOFError("向导问个不停")
            return str(self.inst) if "目录" in prompt else ""

        wiz = S.Wizard(answers={}, interactive=True, input_func=typed, secret_func=typed, out=self.out, err=self.err,
                       env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
        got = wiz.run()
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertTrue(any("Feishu app ID" in p for p in prompts), "语言接上现值之后，后面的提示该是英文：\n" + "\n".join(prompts))
        self.assertEqual(json.loads((self.inst / "config.json").read_text(encoding="utf-8"))["language"], "en", "回车该保留实例现值的语言")

    def test_omitted_controller_keeps_the_instance_value(self):
        """重跑时省略 agent：主控保持实例现值，不换回清单里的第一个。"""
        exe(self.bin / "agy", AGY_TWO_MODELS % sys.executable)
        self.assertTrue(self.run_wizard(self.answers(agent="agy"))["ok"], self.err.getvalue())
        again = self.answers()
        again.pop("agent")
        got = self.run_wizard(again)
        self.assertTrue(got["ok"], self.err.getvalue())
        rt = json.loads((self.inst / "state" / "runtime.json").read_text(encoding="utf-8"))
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((rt["ctrl"]["agent"], cfg["tasks"]["default_agent"]), ("agy", "agy"), "省略主控时该保持实例现值")

    def test_omitted_model_keeps_the_instance_value(self):
        """重跑时省略 model：模型保持实例现值，不换回清单里的第一个。"""
        exe(self.bin / "agy", AGY_TWO_MODELS % sys.executable)
        self.assertTrue(self.run_wizard(self.answers(agent="agy", model="gemini-b"))["ok"], self.err.getvalue())
        got = self.run_wizard(self.answers(agent="agy"))
        self.assertTrue(got["ok"], self.err.getvalue())
        rt = json.loads((self.inst / "state" / "runtime.json").read_text(encoding="utf-8"))
        cat = json.loads((self.inst / "state" / "agents-models.json").read_text(encoding="utf-8"))
        self.assertEqual((rt["ctrl"].get("model"), cat["defaults"]["agy"]["model"]), ("gemini-b", "gemini-b"), "省略模型时该保持实例现值")

    def test_interactive_typed_controller_wins_even_when_it_is_the_listed_default(self):
        """已有实例的主控是 agy，交互式重跑时明确输入 claude（它也是清单缺省）：按明说的算，写成 claude；
        只有回车才算“用缺省”，才沿用实例现值 agy。"""
        exe(self.bin / "agy", AGY_TWO_MODELS % sys.executable)
        self.assertTrue(self.run_wizard(self.answers(agent="agy", model="gemini-b"))["ok"], self.err.getvalue())

        def controller_after(answer):
            def typed(prompt):
                if "选主控智能体" in prompt: return answer
                if "实例目录" in prompt: return str(self.inst)
                return ""
            wiz = S.Wizard(answers={}, interactive=True, input_func=typed, secret_func=typed, out=self.out, err=self.err,
                           env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
            got = wiz.run()
            self.assertTrue(got["ok"], self.err.getvalue())
            rt = json.loads((self.inst / "state" / "runtime.json").read_text(encoding="utf-8"))
            cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
            return rt["ctrl"], cfg["tasks"]["default_agent"]

        self.assertEqual(controller_after(""), ({"agent": "agy", "model": "gemini-b"}, "agy"), "回车才是用缺省：该沿用实例现值")
        self.assertEqual(controller_after("claude"), ({"agent": "claude"}, "claude"), "明确输入的 claude 被实例现值盖掉了")

    def test_interactive_rerun_on_custom_wecom_instance_keeps_the_channel(self):
        """企微实例放在自定义目录，交互式重跑一路回车：问完实例目录后接上现值渠道去问 Bot ID，不掉进飞书 App ID。"""
        first = self.answers(im="wecom", app_id="", app_secret="", bot_id="bot-1", bot_secret="wecom-secret-1", owner_userid="owner1")
        self.assertTrue(self.run_wizard(first)["ok"], self.err.getvalue())
        prompts = []

        def typed(prompt):
            prompts.append(prompt)
            if len(prompts) > 40: raise EOFError("向导问个不停")
            return str(self.inst) if "实例目录" in prompt else ""

        wiz = S.Wizard(answers={}, interactive=True, input_func=typed, secret_func=typed, out=self.out, err=self.err,
                       env=dict(self.env), im_validator=self.validator, scaffold_runner=self.scaffold)
        got = wiz.run()
        self.assertTrue(got["ok"], self.err.getvalue())
        self.assertEqual([p for p in prompts if "App ID" in p or "飞书" in p], [], "回车该接上实例现值的企微渠道，却问起了飞书")
        self.assertTrue(any("Bot ID" in p for p in prompts), "该去问企微的 Bot ID：\n" + "\n".join(prompts))
        cfg = json.loads((self.inst / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["channels"]["wecom"]["enabled"], cfg["channels"]["feishu"]["enabled"]), (True, False))


# ---------- 服务这一头：启动时读到残留的换入日志（服务单元的 ExecStartPre 带 - ，没还原干净也不挡启动） ----------
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import InstBase  # noqa: E402

JOURNAL_WORDS = ("上次安装/升级没收尾", "新旧混", "已经换成新的 2 条：current, hooks", "还是旧的、没换到的 2 条：config.json, /home/o/.claude/settings.json", "怎么办")


class LeftoverJournalNoticeTest(InstBase):
    """实例里留着上次没还原干净的换入日志：/status 和启动后给主人的第一条消息都说清上次安装/升级没收尾、
    哪些文件可能是新旧混的（已换入的是新的，没换到的还是旧的）、怎么办；只读，不动日志和实例。"""

    def setUp(self):
        super().setUp()
        self.b, self.inst = self.e.b, self.e.inst
        self.journal = self.inst / ".yb-setup-journal.json"
        self.addCleanup(lambda: self.journal.unlink(missing_ok=True))
        # 备份在本实例的暂存目录里（实例旁边的 .<名字>.yb-setup-*）：别处的日志按不合格处理
        self.bak_dir = os.path.join(os.path.dirname(str(self.inst)), f".{self.inst.name}.yb-setup-test0000", "backup")

    def leave_journal(self):
        """换到一半被打断的样子：current、hooks 已经是新的，config.json 和实例外的一份还是旧的。"""
        inst = str(self.inst)
        self.journal.write_text(json.dumps({"inst": inst, "backup": self.bak_dir, "entries": [
            {"final": os.path.join(inst, "current"), "bak": os.path.join(self.bak_dir, "0002-current"), "kind": "link", "whole": False, "done": True},
            {"final": os.path.join(inst, "hooks"), "bak": None, "kind": None, "whole": True, "done": True},
            {"final": os.path.join(inst, "config.json"), "bak": os.path.join(self.bak_dir, "0003-config.json"), "kind": "file", "whole": False},
            {"final": "/home/o/.claude/settings.json", "bak": os.path.join(self.bak_dir, "0004-settings.json"), "kind": "file", "whole": False},
        ]}), encoding="utf-8")

    def assertWords(self, text, words=None):
        for w in (JOURNAL_WORDS + (self.bak_dir,)) if words is None else words: self.assertIn(w, text, w)

    def test_status_names_the_leftover_journal_and_what_is_mixed(self):
        """/status：上次安装/升级没收尾、哪两条是新的、哪两条还是旧的、备份在哪、怎么办；日志一个字节不动。"""
        self.leave_journal()
        before = self.journal.read_bytes()
        self.assertWords(self.b.status_text(self.e.ev("/status", chat_type="p2p")))
        self.assertEqual(self.journal.read_bytes(), before, "只读：/status 不动换入日志")

    def test_startup_message_is_the_first_thing_the_owner_hears(self):
        """启动后给主人的第一条消息：别的启动消息（升级没收尾、缺依赖、配置护栏、启动体检）之前先说它。"""
        self.leave_journal()
        said = []; self.b.owner_say = lambda text: said.append(text) or True
        text = self.b.install_leftover_notice()
        self.assertEqual(said, [text])
        self.assertWords(text)
        src = inspect.getsource(self.b.main)
        first = src.index("install_leftover_notice()")
        for later in ("updates.recover()", "deps_missing()", "config_problem_lines_or_error()", "startup_check()"):
            self.assertLess(first, src.index(later), f"启动消息里它要排在 {later} 前面")

    def test_no_journal_means_nothing_is_said(self):
        """收尾干净的实例：/status 里没有这一项，启动后也不多发这条消息。"""
        self.assertNotIn("上次安装/升级没收尾", self.b.status_text(self.e.ev("/status", chat_type="p2p")))
        said = []; self.b.owner_say = lambda text: said.append(text) or True
        self.assertEqual(self.b.install_leftover_notice(), ""); self.assertEqual(said, [])

    def test_unreadable_journal_and_a_broken_check_are_both_spelled_out(self):
        """日志读不了：说清是哪一份、怎么办；这一项检查自己出错：/status 和启动消息里也不许悄悄没有。"""
        self.journal.write_text("{not json", encoding="utf-8")
        unreadable = ("上次安装/升级没收尾", "读不了", "查不出来", ".yb-setup-journal.json", "新旧混", "手工核对还原")
        self.assertWords(self.b.status_text(self.e.ev("/status", chat_type="p2p")), unreadable)
        said = []; self.b.owner_say = lambda text: said.append(text) or True
        self.b.install_leftover_notice(); self.assertWords(said[0], unreadable)
        real = self.b.install_problem_lines
        def broken(): raise RuntimeError("注入：检查坏了")
        self.b.install_problem_lines = broken
        try:
            st = self.b.status_text(self.e.ev("/status", chat_type="p2p"))
            self.assertIn("配置体检没跑成，服务已记录", st); self.assertIn("/status log", st); self.assertNotIn("RuntimeError", st)
            self.b.install_leftover_notice()
            self.assertWords(said[1], ("配置体检没跑成，服务已记录", "/status log"))
            self.assertNotIn("RuntimeError", said[1])
        finally:
            self.b.install_problem_lines = real

    def test_english_says_the_same_thing(self):
        """英文：同样说清没收尾、哪两条新的、哪两条旧的、怎么办。"""
        self.leave_journal()
        i18n = importlib.util.spec_from_file_location("yb_setup_wizard_test_i18n", ROOT / "app" / "i18n.py")
        i18n = importlib.util.module_from_spec(i18n); i18n.__loader__.exec_module(i18n)
        sj = importlib.util.spec_from_file_location("yb_setup_wizard_test_journal", ROOT / "app" / "setupjournal.py")
        sj = importlib.util.module_from_spec(sj); sj.__loader__.exec_module(sj)
        text = "\n".join(sj.leftover_lines(str(self.inst), lambda key, **kw: i18n.tr("en", key, **kw)))
        for w in ("did not finish", "mix of old and new", "2 already swapped to the new version: current, hooks", "2 still the old version, not swapped: config.json, /home/o/.claude/settings.json", "What to do", self.bak_dir):
            self.assertIn(w, text, w)

    def test_journal_with_an_invalid_entry_is_called_corrupt_and_listed(self):
        """日志有条目不合格（替换的条目 bak 坏成 null）：/status 和启动消息按损坏处理说清是哪一份、哪一条、为什么、怎么办。"""
        self.leave_journal()
        j = json.loads(self.journal.read_text(encoding="utf-8")); j["entries"][2]["bak"] = None
        self.journal.write_text(json.dumps(j), encoding="utf-8")
        before = self.journal.read_bytes()
        words = ("上次安装/升级没收尾", "不合格", "第 3 条", "config.json", "却没有备份路径", "新旧混", "手工核对还原")
        self.assertWords(self.b.status_text(self.e.ev("/status", chat_type="p2p")), words)
        self.assertEqual(self.journal.read_bytes(), before, "只读：/status 不动换入日志")


if __name__ == "__main__":
    unittest.main()
