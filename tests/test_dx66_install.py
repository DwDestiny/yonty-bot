"""首次安装与上手门槛：pyproject 元数据、统一 CLI、install.sh 与 Docker 配置的行为测试。

Input:  仓库的 pyproject.toml、VERSION、scripts/cli.py、install.sh、docker/Dockerfile、
        docker/docker-compose.yml 与 .dockerignore；用子进程实际运行 CLI、bash 和 shell 语法检查
Output: unittest 结果
Pos:    tests/ 下按功能放的安装产物测试，不连网、不启动真实智能体、不写仓库
"""
import importlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:  # Python 3.11+ 标准库；本地 3.10 开发环境退回已装的 tomli
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - CI 使用 3.11+ 的 tomllib
    import tomli as tomllib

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


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *args], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=30)


class InstallArtifactsTest(unittest.TestCase):
    def test_pyproject_and_cli_version_match(self):
        self.assertTrue(PYPROJECT.is_file(), "缺少 pyproject.toml")
        data = tomllib.loads(read(PYPROJECT))
        project = data["project"]
        build = data["build-system"]
        self.assertEqual(build["requires"], ["setuptools>=61"])
        self.assertEqual(build["build-backend"], "setuptools.build_meta")
        self.assertEqual(project["name"], "yonty-bot")
        self.assertEqual(project["requires-python"], ">=3.11")
        self.assertEqual(project["license"], {"text": "MIT"})
        self.assertIn("version", project["dynamic"])
        self.assertEqual(project.get("dependencies", []), [])
        self.assertTrue(project.get("keywords"), "keywords 不能为空")
        self.assertTrue(project.get("classifiers"), "classifiers 不能为空")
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
            for word in ("Python", "git", "Node.js", *(("claude", "agy", "codex", "devin", "pi", "zcode"))):
                self.assertIn(word, result.stdout)
            self.assertNotIn(home, text, "doctor 泄露了本机家目录")
            for value in sensitive_env:
                self.assertNotIn(value, text, "doctor 泄露了环境里的敏感值")
        en = run_cli("doctor", "--lang", "en")
        zh = run_cli("doctor", "--lang", "zh")
        self.assertIn("Summary", en.stdout)
        self.assertIn("结论", zh.stdout)

    def test_install_script_syntax_and_dry_run(self):
        self.assertTrue(INSTALL.is_file(), "缺少 install.sh")
        self.assertEqual(stat.S_IMODE(os.stat(INSTALL).st_mode), 0o755, "install.sh 必须是 0755")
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

    def test_docker_files_non_root_and_clean(self):
        for path in (DOCKERFILE, COMPOSE, DOCKERIGNORE):
            self.assertTrue(path.is_file(), f"缺少 {path.relative_to(ROOT)}")
            self.assertGreater(path.stat().st_size, 0, f"{path.relative_to(ROOT)} 为空")

        dockerfile = read(DOCKERFILE)
        self.assertIn("FROM python:3.12-slim", dockerfile)
        self.assertIn("git", dockerfile)
        self.assertIn("ca-certificates", dockerfile)
        self.assertRegex(dockerfile, r"(?i)node[:\s]+20|node:20")
        users = re.findall(r"(?m)^\s*USER\s+(\S+)", dockerfile)
        self.assertTrue(users and users[-1] != "root", f"最后 USER 必须是非 root：{users}")
        self.assertEqual(users[-1], "yonty")
        self.assertIn("useradd", dockerfile)
        self.assertRegex(dockerfile, r"CMD\s+\[\"python3\",\s*\"scripts/cli\.py\",\s*\"demo\",\s*\"--auto\"\]")
        self.assertIn("bridge.py", dockerfile)

        compose = read(COMPOSE)
        self.assertIn("yonty-bot:", compose)
        self.assertIn("restart: unless-stopped", compose)
        self.assertIn("./instance:/data/instance", compose)
        self.assertIn("healthcheck", compose)
        self.assertNotRegex(compose, r"(?m)^\s*(app_secret|bot_secret|password|token)\s*[:=]\s*\S+")
        self.assertNotRegex(compose, r"\bsk-[A-Za-z0-9]{8,}")

        ignore = read(DOCKERIGNORE)
        for needle in (".git", "_tmp", "__pycache__", ".factory", "*.log", ".env"):
            self.assertIn(needle, ignore)

        for rel in ("docker/Dockerfile", "docker/docker-compose.yml", ".dockerignore", "install.sh", "scripts/cli.py", "pyproject.toml"):
            text = read(ROOT / rel)
            self.assertNotRegex(text, REAL_ID, f"{rel} 含疑似真实 ID")
            self.assertNotIn(str(Path.home()), text, f"{rel} 含本机家目录")


if __name__ == "__main__":
    unittest.main()
