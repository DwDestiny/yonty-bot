"""首次安装与上手门槛：pyproject 元数据、统一 CLI、install.sh 与 Docker 配置的行为测试。

Input:  仓库的 pyproject.toml、VERSION、scripts/cli.py、scripts/demo.py、install.sh、
        docker/Dockerfile、docker/docker-compose.yml 与 .dockerignore；用子进程实际运行
        CLI、bash 和 shell 语法检查
Output: unittest 结果
Pos:    tests/ 下按功能放的安装产物测试，不连网、不启动真实智能体、不写仓库
"""
import fnmatch
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

try:
    import tomllib as _tomllib
except ModuleNotFoundError:  # Python 3.9/3.10：有 tomli 就用，没有再退回内置的极简解析
    try:
        import tomli as _tomllib
    except ModuleNotFoundError:
        _tomllib = None

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
PYPROJECT = ROOT / "pyproject.toml"
CLI = ROOT / "scripts" / "cli.py"
INSTALL = ROOT / "install.sh"
DOCKERFILE = ROOT / "docker" / "Dockerfile"
COMPOSE = ROOT / "docker" / "docker-compose.yml"
DOCKERIGNORE = ROOT / ".dockerignore"
REAL_ID = re.compile(r"\b(?:ou|oc|cli)_[0-9a-f]{12,}\b")


def read(path):
    return Path(path).read_text(encoding="utf-8")


def _parse_toml_fallback(text):
    """Read the small TOML subset used by pyproject.toml when tomllib/tomli are absent (Python 3.9)."""
    root = {}
    table = root

    def strip_comment(line):
        out = []
        quote = None
        escaped = False
        for ch in line:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if quote == '"' and ch == "\\":
                out.append(ch)
                escaped = True
                continue
            if quote:
                out.append(ch)
                if ch == quote:
                    quote = None
                continue
            if ch in ('"', "'"):
                quote = ch
                out.append(ch)
                continue
            if ch == "#":
                break
            out.append(ch)
        return "".join(out).strip()

    def split_top(text, sep):
        parts = []
        start = 0
        depth = 0
        quote = None
        escaped = False
        for idx, ch in enumerate(text):
            if escaped:
                escaped = False
                continue
            if quote == '"' and ch == "\\":
                escaped = True
                continue
            if quote:
                if ch == quote:
                    quote = None
                continue
            if ch in ('"', "'"):
                quote = ch
            elif ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == sep and depth == 0:
                parts.append(text[start:idx])
                start = idx + 1
        parts.append(text[start:])
        return parts

    def balanced(text):
        depth = 0
        quote = None
        escaped = False
        for ch in text:
            if escaped:
                escaped = False
                continue
            if quote == '"' and ch == "\\":
                escaped = True
                continue
            if quote:
                if ch == quote:
                    quote = None
                continue
            if ch in ('"', "'"):
                quote = ch
            elif ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
        return depth <= 0

    def unquote(key):
        key = key.strip()
        if key.startswith('"'):
            return json.loads(key)
        if key.startswith("'"):
            return key[1:-1]
        return key

    def parse_value(raw):
        value = raw.strip()
        if value.startswith("["):
            inner = value[1:-1]
            return [parse_value(p) for p in split_top(inner, ",") if p.strip()]
        if value.startswith("{"):
            out = {}
            for part in split_top(value[1:-1], ","):
                if not part.strip():
                    continue
                key, val = part.split("=", 1)
                out[unquote(key)] = parse_value(val)
            return out
        if value.startswith('"'):
            return json.loads(value)
        if value.startswith("'"):
            return value[1:-1]
        if value in ("true", "false"):
            return value == "true"
        try:
            return int(value)
        except ValueError:
            return value

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = strip_comment(lines[i])
        i += 1
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and "=" not in line:
            table = root
            for part in line[1:-1].split("."):
                table = table.setdefault(unquote(part), {})
            continue
        key, raw = line.split("=", 1)
        value = raw.strip()
        while not balanced(value) and i < len(lines):
            value += "\n" + strip_comment(lines[i])
            i += 1
        table[unquote(key)] = parse_value(value)
    return root


def load_toml(text):
    if _tomllib is not None:
        return _tomllib.loads(text)
    return _parse_toml_fallback(text)


def glob_match(rel, pattern):
    """Match a POSIX relative path against a package-data glob (``**`` matches zero or more segments)."""
    rel_parts = tuple(rel.split("/"))
    pat_parts = tuple(pattern.split("/"))

    def match(i, j):
        if j == len(pat_parts):
            return i == len(rel_parts)
        if pat_parts[j] == "**":
            if match(i, j + 1):
                return True
            return i < len(rel_parts) and match(i + 1, j)
        if i == len(rel_parts):
            return False
        return fnmatch.fnmatchcase(rel_parts[i], pat_parts[j]) and match(i + 1, j + 1)

    return match(0, 0)


def run_cli(*args, timeout=30):
    return subprocess.run([sys.executable, str(CLI), *args], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=timeout)


class InstallArtifactsTest(unittest.TestCase):
    def test_pyproject_and_cli_version_match(self):
        self.assertTrue(PYPROJECT.is_file(), "缺少 pyproject.toml")
        data = load_toml(read(PYPROJECT))
        project = data["project"]
        build = data["build-system"]
        self.assertEqual(build["requires"], ["setuptools>=61"])
        self.assertEqual(build["build-backend"], "setuptools.build_meta")
        self.assertEqual(project["name"], "yonty-bot")
        self.assertEqual(project["requires-python"], ">=3.9")
        self.assertEqual(project["license"], {"text": "MIT"})
        self.assertIn("version", project["dynamic"])
        self.assertEqual(project.get("dependencies", []), [])
        self.assertTrue(project.get("keywords"), "keywords 不能为空")
        self.assertTrue(project.get("classifiers"), "classifiers 不能为空")
        for version in ("3.9", "3.10", "3.11", "3.12"):
            self.assertIn("Programming Language :: Python :: " + version, project["classifiers"])
        urls = project.get("urls", {})
        self.assertTrue(any("github.com/DwDestiny/yonty-bot" in url for url in urls.values()), urls)
        self.assertEqual(data["tool"]["setuptools"]["dynamic"]["version"], {"file": ["VERSION"]})

        scripts = project["scripts"]
        self.assertEqual(scripts.get("yonty-bot"), "scripts.cli:main")
        find = data["tool"]["setuptools"]["packages"]["find"]
        included = find["include"]
        self.assertTrue(any(item == "app" or item.startswith("app.") or item == "app*" for item in included), included)
        self.assertTrue(any(item == "scripts" or item.startswith("scripts.") or item == "scripts*" for item in included), included)
        self.assertTrue(find.get("namespaces"), "app/ 与 scripts/ 没有 __init__.py，需要 namespaces = true")

        package_data = data["tool"]["setuptools"].get("package-data")
        self.assertIsInstance(package_data, dict, "pyproject 缺少 tool.setuptools.package-data")
        patterns = []
        for key in ("app", "*"):
            patterns.extend(package_data.get(key) or [])
        self.assertTrue(patterns, "package-data 必须覆盖 app/ 下的非 .py 运行时资源")
        missing = []
        for path in repo_files("app"):
            if not path.is_file() or path.suffix == ".py":
                continue
            rel = path.relative_to(ROOT / "app").as_posix()
            if not any(glob_match(rel, pattern) for pattern in patterns):
                missing.append(rel)
        self.assertEqual([], missing, f"package-data 未覆盖 app/ 资源：{missing[:10]}")

        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        cli = importlib.import_module("scripts.cli")
        self.assertTrue(callable(cli.main), "scripts.cli:main 必须可调用")

        version = read(VERSION_FILE).strip()
        result = run_cli("version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"yonty-bot {version}\n")

        help_result = run_cli("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        for name in ("version", "demo", "setup", "doctor", "help"):
            self.assertIn(name, help_result.stdout)
        self.assertIn("install.sh --demo", help_result.stdout)

        home = str(Path.home())
        sensitive_env = [v for k, v in os.environ.items()
                         if any(word in k.upper() for word in ("SECRET", "TOKEN", "PASSWORD", "API_KEY"))
                         and len(v) >= 8]
        for args in (("doctor",), ("doctor", "--lang", "en"), ("doctor", "--lang", "zh")):
            result = run_cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            text = result.stdout + result.stderr
            for word in ("Python", "git", "Node.js", *(("claude", "agy", "devin", "pi", "zcode"))):
                self.assertIn(word, result.stdout)
            self.assertNotIn("codex", result.stdout, "未支持的 codex 不应出现在 doctor 输出里")
            self.assertNotIn(home, text, "doctor 泄露了本机家目录")
            for value in sensitive_env:
                self.assertNotIn(value, text, "doctor 泄露了环境里的敏感值")
        en = run_cli("doctor", "--lang", "en")
        zh = run_cli("doctor", "--lang", "zh")
        self.assertIn("Summary", en.stdout)
        self.assertIn("结论", zh.stdout)
        for command in ("doctor", "version"):
            for flag in ("--help", "-h"):
                helped = run_cli(command, flag)
                self.assertEqual(helped.returncode, 0, helped.stdout + helped.stderr)
                self.assertIn(command, helped.stdout)
                self.assertTrue("用法" in helped.stdout or "Usage" in helped.stdout, helped.stdout)
                self.assertNotIn("unexpected argument", helped.stderr)

    def test_cli_demo_and_doctor_run(self):
        help_result = run_cli("demo", "--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("Scenarios", help_result.stdout)
        self.assertIn("--auto", help_result.stdout)

        demo = run_cli("demo", "--auto", "--fast", "--lang", "en", timeout=120)
        self.assertEqual(demo.returncode, 0, demo.stdout + demo.stderr)
        for marker in ("Scenario 1", "Scenario 2", "Scenario 3", "Scenario 4",
                       "Verify-Gate", "Approval gate", "PASS", "Summary"):
            self.assertIn(marker, demo.stdout)
        self.assertIn("✓ 1.", demo.stdout)
        self.assertIn("✓ 4.", demo.stdout)

        for args in (("doctor",), ("doctor", "--lang", "zh"), ("doctor", "--lang", "en")):
            result = run_cli(*args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Python", result.stdout)
        self.assertGreaterEqual(sys.version_info, (3, 9))
        zh = run_cli("doctor", "--lang", "zh")
        self.assertIn("Python：正常", zh.stdout)
        en = run_cli("doctor", "--lang", "en")
        self.assertIn("Python: OK", en.stdout)

    def test_install_script_syntax_and_dry_run(self):
        self.assertTrue(INSTALL.is_file(), "缺少 install.sh")
        self.assertNotEqual(os.stat(INSTALL).st_mode & 0o111, 0,
                            "install.sh 必须有可执行权限（0755 或 0775 均可）")
        syntax = subprocess.run(["bash", "-n", str(INSTALL)], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "yb-dryrun-test")
            env = os.environ.copy()
            for key in ("YONTY_BOT_DIR", "YONTY_BOT_REPO", "YONTY_BOT_REF", "YB_DIR", "YB_REPO", "YB_REF"):
                env.pop(key, None)
            result = subprocess.run(["bash", str(INSTALL), "--dry-run", "--dir", target],
                                    cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("python3", result.stdout)
            self.assertIn("[OK] python3", result.stdout)
            self.assertIn(">= 3.9", result.stdout)
            self.assertIn("git", result.stdout)
            self.assertIn("Dry run", result.stdout)
            self.assertIn("Planned steps", result.stdout)
            self.assertIn("Clone", result.stdout)
            self.assertFalse(os.path.exists(target), "dry-run 不应创建目标目录")
            self.assertEqual(os.listdir(tmp), [], "dry-run 不应在临时目录里留下文件")

        help_result = subprocess.run(["bash", str(INSTALL), "--help"], cwd=str(ROOT),
                                     capture_output=True, text=True, timeout=30)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        for flag in ("--dir", "--repo", "--ref", "--dry-run", "--demo", "--no-setup"):
            self.assertIn(flag, help_result.stdout)

    def test_install_script_piped_stdin_without_tty_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "src"
            target = Path(tmp) / "inst"
            setup = repo / "scripts" / "setup.py"
            setup.parent.mkdir(parents=True)
            setup.write_text(
                "import sys\n"
                "print('SETUP_WIZARD_INVOKED', flush=True)\n"
                "line = sys.stdin.readline()\n"
                "if line == '':\n"
                "    print('EOFError: setup wizard got end of input', file=sys.stderr, flush=True)\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
            (repo / "VERSION").write_text("6.6.0\n", encoding="utf-8")
            for args in (
                ["init", "-q", "-b", "main", str(repo)],
                ["-C", str(repo), "add", "."],
                ["-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "init"],
            ):
                git = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True,
                                     text=True, timeout=30)
                self.assertEqual(git.returncode, 0, git.stdout + git.stderr)

            env = os.environ.copy()
            for key in ("YONTY_BOT_DIR", "YONTY_BOT_REPO", "YONTY_BOT_REF", "YB_DIR", "YB_REPO", "YB_REF"):
                env.pop(key, None)
            proc = subprocess.Popen(
                ["bash", "-c",
                 'cat "$1" | bash -s -- --dir "$2" --repo "$3" --ref main',
                 "bash", str(INSTALL), str(target), str(repo)],
                cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, start_new_session=True,
            )
            stdout, stderr = proc.communicate(input="", timeout=60)
            output = stdout + stderr
            self.assertEqual(proc.returncode, 0, output)
            self.assertTrue((target / ".git").is_dir(), "本地仓应克隆成功：" + output)
            self.assertEqual(read(target / "VERSION").strip(), "6.6.0")
            self.assertIn("Cloning", stdout)
            self.assertIn("Non-interactive stdin (no /dev/tty); skipped setup wizard.", stdout)
            self.assertIn(f'Next: cd "{target}" && python3 scripts/setup.py', stdout)
            self.assertNotIn("SETUP_WIZARD_INVOKED", output)
            self.assertNotIn("EOFError", output)

        install_text = read(INSTALL)
        self.assertIn("[ -t 0 ]", install_text, "install.sh 需要区分 stdin 是否终端")
        self.assertIn("< /dev/tty", install_text, "管道执行时向导要能从控制终端读输入")
        syntax = subprocess.run(["bash", "-n", str(INSTALL)], cwd=str(ROOT),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_docker_files_non_root_and_clean(self):
        for path in (DOCKERFILE, COMPOSE, DOCKERIGNORE):
            self.assertTrue(path.is_file(), f"缺少 {path.relative_to(ROOT)}")
            self.assertGreater(path.stat().st_size, 0, f"{path.relative_to(ROOT)} 为空")

        dockerfile = read(DOCKERFILE)
        self.assertIn("FROM python:3.12-slim", dockerfile)
        self.assertIn("git", dockerfile)
        self.assertIn("ca-certificates", dockerfile)
        self.assertIn("bubblewrap", dockerfile)
        self.assertIn("tzdata", dockerfile)
        self.assertIn("apt-get clean", dockerfile)
        self.assertIn("rm -rf /var/lib/apt/lists/*", dockerfile)
        self.assertRegex(dockerfile, r"(?i)node[:\s]+20|node:20")
        users = re.findall(r"(?m)^\s*USER\s+(\S+)", dockerfile)
        self.assertTrue(users and users[-1] != "root", f"最后 USER 必须是非 root：{users}")
        self.assertEqual(users[-1], "yonty")
        self.assertIn("useradd", dockerfile)
        self.assertRegex(dockerfile, r'CMD\s+\["python3",\s*"/app/scripts/cli\.py",\s*"demo",\s*"--auto"\]')
        self.assertNotRegex(dockerfile, r'CMD\s+\["python3",\s*"scripts/cli\.py"')
        self.assertIn("bridge.py", dockerfile)

        compose = read(COMPOSE)
        self.assertIn("yonty-bot:", compose)
        self.assertIn("restart: unless-stopped", compose)
        self.assertIn("context: ..", compose)
        self.assertIn("dockerfile: docker/Dockerfile", compose)
        self.assertIn("${YONTY_INSTANCE_DIR:-../../yonty-instance}:/data/instance", compose)
        self.assertIn("YONTY_INSTANCE_DIR", compose)
        self.assertNotIn("../instance:/data/instance", compose)
        self.assertNotIn("- ./instance:/data/instance", compose)
        self.assertNotIn("creating and configuring ./instance", compose)
        self.assertIn("healthcheck", compose)
        self.assertNotRegex(compose, r"(?m)^\s*(app_secret|bot_secret|password|token)\s*[:=]\s*\S+")
        self.assertNotRegex(compose, r"\bsk-[A-Za-z0-9]{8,}")

        ignore = read(DOCKERIGNORE)
        for needle in ("instance/", "instances/", "state/", "_tmp/", ".factory/", ".git/",
                       "__pycache__/", "*.pyc", "*.log", "*.secret*", "config.json",
                       "secrets/", ".env"):
            self.assertIn(needle, ignore, f".dockerignore 缺少 {needle}")

        for rel in ("docker/Dockerfile", "docker/docker-compose.yml", ".dockerignore",
                    "install.sh", "scripts/cli.py", "pyproject.toml"):
            text = read(ROOT / rel)
            self.assertNotRegex(text, REAL_ID, f"{rel} 含疑似真实 ID")
            self.assertNotIn(str(Path.home()), text, f"{rel} 含本机家目录")


if __name__ == "__main__":
    unittest.main()
