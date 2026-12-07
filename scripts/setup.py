#!/usr/bin/env python3
"""命令行上手向导：交互模式和 --answers 非交互模式走同一套步骤。

Input:  答案 JSON、终端输入、PATH 里的智能体和 IM 命令行；测试可注入 im_validator、scaffold_runner、dep_which
Output: 实例目录里的 config.json、凭据文件（0600，经 app/fsio.py）、scaffold 生成的实例、state/runtime.json 的主控选择
Pos:    scripts/ 下的安装入口；发现复用 app/agents.py，体检复用 app/upgrade.py 的 missing_deps

用法:   python3 scripts/setup.py [--answers answers.json]
        --answers 也可以直接给一段 JSON。答案键见 docs/quickstart.md；嵌套在 steps、im、credentials、instance 下的同名键也认。
"""
import copy
import getpass
import importlib.util
import json
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
MISSING = object()
SECRET_KEYS = ("app_secret", "bot_secret", "secret")


def load_app(name, unique=""):
    path = os.path.join(APP, name + ".py")
    spec = importlib.util.spec_from_file_location("yb_setup_" + name + unique, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


i18n = load_app("i18n")
fsio = load_app("fsio")
upgrade = load_app("upgrade")


def tr(lang, key, **kw):
    return i18n.tr(lang, key, **kw)


# 测试注入点：monkeypatch 这个全局函数即可把真实飞书/企微换成本地假 IM。
# 形状：validate_im(channel, credentials, context) -> bool | (ok, message) | {"ok": bool, "message": str, "data": dict}
validate_im = None


class StepFailure(Exception):
    def __init__(self, why, how=""):
        super().__init__(why)
        self.why, self.how = why, how


class StepAbort(Exception):
    pass


class AnswerBook:
    """非交互答案。值是列表时，每次取下一项：同一步失败后可只重试这一步。"""
    FIELD_ALIASES = {
        "language": ("language", "lang", "语言"),
        "agent": ("agent", "controller", "main_agent", "master", "主控", "主控智能体"),
        "model": ("model", "agent_model", "模型"),
        "im": ("im", "channel", "channel_type", "IM", "渠道"),
        "instance_dir": ("instance_dir", "instance", "dir", "path", "target", "实例目录"),
        "workdir": ("workdir", "work_dir", "工作目录"),
        "name": ("name", "bot_name", "机器人名字"),
        "owner_name": ("owner_name", "owner", "主人名字"),
        "owner_open_id": ("owner_open_id", "owner_id", "主人open_id"),
        "bot_open_id": ("bot_open_id", "bot_id_open", "机器人open_id"),
        "owner_userid": ("owner_userid", "wecom_owner", "主人userid"),
        "app_id": ("app_id", "appId", "appid", "feishu_app_id"),
        "app_secret": ("app_secret", "appSecret", "secret", "feishu_app_secret"),
        "bot_id": ("bot_id", "wecom_bot_id"),
        "bot_secret": ("bot_secret", "wecom_secret", "wecom_bot_secret", "secret"),
    }

    def __init__(self, raw):
        self.raw = copy.deepcopy(raw) if isinstance(raw, dict) else {}
        self.used_lists = set()

    @staticmethod
    def norm(key):
        return str(key or "").strip().lower().replace("-", "_")

    def aliases(self, field):
        return self.FIELD_ALIASES.get(field, (field,))

    def containers(self, step, channel=""):
        """从最具体到最平铺列答案容器；steps.<step>.credentials 这种自然嵌套也认。"""
        out = []
        def add(x):
            if isinstance(x, dict) and all(x is not y for y in out): out.append(x)
        steps = self.raw.get("steps")
        stepbox = steps.get(step) if isinstance(steps, dict) else None
        for box in (stepbox, self.raw.get(step)):
            if isinstance(box, dict):
                for key in ("credentials", "im", channel, "instance"): add(box.get(key))
                add(box)
        for key in (channel, "im", "credentials", "instance"): add(self.raw.get(key))
        add(self.raw)
        return out

    def get(self, field, step, default=MISSING, channel=""):
        names = {self.norm(x) for x in self.aliases(field)}
        for box in self.containers(step, channel):
            for key, val in box.items():
                if self.norm(key) not in names: continue
                if isinstance(val, list):
                    if not val: continue
                    self.used_lists.add((step, field))
                    return val.pop(0)
                return val
        return default

    def can_retry(self, step):
        """答案里还有留给这一步的下一份候选值。"""
        channel = str(self.raw.get("im") or self.raw.get("channel") or "")
        for box in self.containers(step, channel):
            for val in box.values():
                if isinstance(val, list) and val: return True
        return False

    def peek(self, field, step, channel=""):
        """看一个答案但不消耗；用于跨步缺省（比如按 instance_dir 预读旧配置）。"""
        names = {self.norm(x) for x in self.aliases(field)}
        for box in self.containers(step, channel):
            for key, val in box.items():
                if self.norm(key) not in names: continue
                if isinstance(val, list):
                    if val: return val[0]
                    continue
                return val
        return None



def load_answers(text):
    try:
        if os.path.exists(os.path.expanduser(text)):
            with open(os.path.expanduser(text), encoding="utf-8") as f: text = f.read()
    except (OSError, TypeError):
        pass
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as e:
        raise ValueError("answers JSON is invalid: " + str(e)) from e
    if not isinstance(data, dict): raise ValueError("answers JSON must be an object")
    return data


def redact(text, secrets):
    out = str(text or "")
    for sec in secrets:
        if sec: out = out.replace(str(sec), "******")
    return out


def redact_obj(obj, secrets):
    if isinstance(obj, str): return redact(obj, secrets)
    if isinstance(obj, list): return [redact_obj(x, secrets) for x in obj]
    if isinstance(obj, tuple): return tuple(redact_obj(x, secrets) for x in obj)
    if isinstance(obj, dict): return {k: redact_obj(v, secrets) for k, v in obj.items()}
    return obj


def call_validator(fn, channel, creds, context):
    """测试注入的假 IM 可能写 (channel, creds, context) 或更短的 (channel, creds)；两种都接。"""
    import inspect
    payload = dict(creds)
    if "bot_secret" in payload: payload.setdefault("secret", payload["bot_secret"])
    if "app_secret" in payload: payload.setdefault("secret", payload["app_secret"])
    try:
        sig = inspect.signature(fn)
        positional = [x for x in sig.parameters.values() if x.kind in (x.POSITIONAL_ONLY, x.POSITIONAL_OR_KEYWORD)]
        varargs = any(x.kind == x.VAR_POSITIONAL for x in sig.parameters.values())
        argc = 3 if varargs or len(positional) >= 3 else max(1, len(positional))
    except (TypeError, ValueError):
        argc = 3
    if argc <= 1: return fn(payload)
    if argc == 2: return fn(channel, payload)
    return fn(channel, payload, context)


def norm_validation(result):
    if isinstance(result, dict):
        return bool(result.get("ok")), str(result.get("message") or result.get("error") or ""), dict(result.get("data") or result)
    if isinstance(result, (tuple, list)) and result:
        msg = str(result[1]) if len(result) > 1 else ""
        data = result[2] if len(result) > 2 and isinstance(result[2], dict) else {}
        return bool(result[0]), msg, data
    return bool(result), "", {}


class Wizard:
    def __init__(self, answers=None, interactive=True, input_func=None, secret_func=None, out=None, err=None,
                 env=None, im_validator=None, scaffold_runner=None, dep_which=None, command_runner=None):
        self.answers = AnswerBook(answers or {})
        self.interactive = bool(interactive)
        self.input = input_func or input
        self.secret_input = secret_func or getpass.getpass
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self.env = dict(os.environ if env is None else env)
        self.im_validator = im_validator
        self.scaffold_runner = scaffold_runner
        self.dep_which = dep_which
        self.command_runner = command_runner
        self.lang = "zh"
        self.secrets = []
        self._wecom_secret = ""
        self.data = {"steps": {}}
        self.tmp = tempfile.TemporaryDirectory(prefix="yonty-setup-")

    def close(self):
        self.tmp.cleanup()

    def say(self, text="", error=False):
        print(redact(text, self.secrets), file=(self.err if error else self.out))

    def T(self, key, **kw):
        return tr(self.lang, key, **kw)

    def ask(self, field, step, prompt_key, default="", secret=False, choices=(), channel="", required=True, **fmt):
        prompt = self.T(prompt_key, default=default, **fmt)
        if self.interactive:
            while True:
                fn = self.secret_input if secret else self.input
                val = fn(prompt + " ")
                if not val and default not in (None, MISSING): val = str(default)
                val = str(val).strip()
                if not val and not required: return ""
                if val and (not choices or val.lower() in choices): return val
                self.say(self.T("setup.bad_choice", choices="/".join(choices) if choices else " "), error=True)
        val = self.answers.get(field, step, MISSING, channel)
        if val is MISSING:
            if default not in (None, MISSING) and default != "": return str(default)
            raise StepFailure(self.T("setup.answer_missing", field=field), self.T("setup.answer_missing_how", field=field))
        val = str(val).strip()
        if not val and required: raise StepFailure(self.T("setup.value_required", field=field), self.T("setup.answer_missing_how", field=field))
        if choices and val.lower() not in choices:
            raise StepFailure(self.T("setup.bad_choice", choices="/".join(choices)), self.T("setup.answer_bad_how", field=field))
        return val

    def confirm_continue(self, step):
        if not self.interactive: return
        while True:
            val = self.input(self.T("setup.continue_prompt") + " ").strip().lower()
            if val in ("", "c", "continue", "y", "yes", "继续"): return
            if val in ("r", "retry", "重试"): raise StepFailure(self.T("setup.retry_step"), "")
            if val in ("q", "quit", "abort", "放弃"): raise StepAbort()
            self.say(self.T("setup.bad_choice", choices="Enter/r/q"), error=True)

    def run_cmd(self, argv, input_text=None, timeout=30, cwd=None):
        if self.command_runner: return self.command_runner(argv, input_text=input_text, timeout=timeout, env=dict(self.env), cwd=cwd)
        try:
            if input_text is not None:
                return subprocess.run(argv, input=input_text, capture_output=True, text=True, timeout=timeout, env=dict(self.env), cwd=cwd)
            return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=dict(self.env), stdin=subprocess.DEVNULL, cwd=cwd)
        except OSError as e:
            return subprocess.CompletedProcess(argv, 127, "", f"{type(e).__name__}: {e}")
        except subprocess.TimeoutExpired as e:
            return subprocess.CompletedProcess(argv, 124, e.stdout or "", (e.stderr or "") + " timeout")

    def which(self, cmd):
        if callable(self.dep_which): return self.dep_which(cmd)
        if isinstance(self.dep_which, dict): return self.dep_which.get(cmd)
        return shutil.which(cmd, path=self.env.get("PATH"))

    def expand(self, path):
        """按注入的 HOME 展开 ~，测试不碰真 home；运行时 self.env 就是 os.environ。"""
        p = str(path or "")
        home = str(self.env.get("HOME") or os.path.expanduser("~"))
        if p == "~": return home
        if p.startswith("~/"): return os.path.join(home, p[2:])
        return os.path.expanduser(p)

    # ---------- 步骤 2：智能体发现 ----------
    def load_agents(self):
        agents = load_app("agents", str(id(self)))
        cat = os.path.join(self.tmp.name, "agents-models.json")
        agents._cat_path = lambda: cat   # 向导还没实例：清单缓存只放在本次临时目录，发现逻辑本身不复制
        agents.PROBE_TIMEOUT = min(getattr(agents, "PROBE_TIMEOUT", 30), 8)
        return agents

    def localized_agent_why(self, info):
        """agents.py 面向运行实例默认中文；向导按自己选的语言重写状态类原因，外部 CLI 的原文尾巴仍原样保留。"""
        status = str(info.get("status") or "")
        if status == "not_configured": return self.T("setup.agent_not_configured")
        if status == "missing_config": return self.T("setup.agent_missing_config", missing=", ".join(info.get("missing") or []))
        if status == "no_model": return self.T("setup.agent_no_model")
        if status == "not_ready": return self.T("setup.agent_not_ready")
        if status == "config_error": return self.T("setup.agent_config_error")
        return str(info.get("why") or "")

    def detect_agents(self):
        agents = self.load_agents()
        rows = []
        old_env = {k: os.environ.get(k) for k in ("PATH", "HOME")}
        for k in old_env:
            if self.env.get(k): os.environ[k] = self.env[k]
        try:
            for name in agents.AGENTS:
                cls = agents.AGENTS[name]
                confsrc = {"agents": {}}
                try:
                    info = agents.profile(confsrc, name, probe=True, probe_configured=True, wait_probe=True, bootstrap=True)
                except Exception as e:
                    info = {"installed": False, "status": "unusable", "why": f"{type(e).__name__}: {e}", "catalog": {}, "models": [], "program": ""}
                entry = info.get("catalog") or {}
                login, usable, why = entry.get("login"), False, self.localized_agent_why(info)
                if getattr(cls, "builtin", False):
                    program = info.get("program") or agents._exe(agents._deps_bin(name))
                    if program:
                        rc, out, tail = agents._cli([program, "auth", "status"], timeout=8)
                        low = (out + "\n" + tail).lower()
                        login = bool(rc == 0 and not any(x in low for x in ("not logged in", "not signed in", "unauthorized", "login blocked")))
                        usable = login
                        if not login: why = tail or self.T("setup.agent_not_logged_in")
                    else:
                        login, why = False, info.get("why") or self.T("setup.agent_not_installed", bin=name)
                elif getattr(cls, "discover", False):
                    errtext = str(entry.get("error") or info.get("why") or "").lower()
                    if login is None and any(x in errtext for x in ("not logged in", "not signed in", "login required", "please login", "please log in", "unauthorized", "authentication")):
                        login = False
                    usable = bool(info.get("installed") and entry.get("ok") and login is not False and (entry.get("models") or info.get("models")))
                    if not usable:
                        if not info.get("installed"): why = info.get("why") or self.T("setup.agent_not_installed", bin=name)
                        elif login is False: why = self.T("setup.agent_not_logged_in")
                        elif not why: why = str(entry.get("error") or self.T("setup.agent_unusable"))
                rows.append({"name": name, "label": getattr(cls, "label", name), "installed": bool(info.get("installed")),
                             "login": login, "usable": usable, "status": info.get("status") or "", "why": why,
                             "models": list(info.get("models") or entry.get("models") or []), "efforts": list(info.get("efforts") or []),
                             "program": info.get("program") or ""})
        finally:
            for k, v in old_env.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v
        return rows

    def step_language(self):
        loc = str(self.answers.peek("language", "language") or "")
        if not loc:
            loc = str(self.env.get("LC_ALL") or self.env.get("LC_MESSAGES") or self.env.get("LANG") or locale.getlocale()[0] or "").lower()
        default = "en" if loc.startswith("en") else "zh"
        lang = self.ask("language", "language", "setup.language_prompt", default=default, choices=("zh", "en"))
        self.lang = lang.lower()
        self.data["language"] = self.lang
        self.data["steps"]["language"] = "done"

    LOGIN_COMMANDS = {
        "claude": "claude auth login",
        "agy": "agy auth login",
        "devin": "devin auth login",
        "pi": "pi auth login",
        "zcode": "zcode auth login",
    }

    def step_detect(self):
        rows = self.detect_agents()
        self.data["agents"] = rows
        self.say(self.T("setup.detect_title"))
        for row in rows:
            state = self.T("setup.agent_usable") if row["usable"] else self.T("setup.agent_not_usable")
            why = "" if row["usable"] else " — " + (row["why"] or row["status"] or self.T("setup.agent_unusable"))
            self.say(self.T("setup.agent_line", label=row["label"], name=row["name"], state=state, why=why))
            if not row["usable"] and row["installed"] and row["login"] is False:
                self.say(self.T("setup.agent_login_command", command=self.LOGIN_COMMANDS.get(row["name"], row["name"] + " auth login")))
        if not any(r["usable"] for r in rows):
            raise StepFailure(self.T("setup.no_usable_agent"), self.T("setup.no_usable_agent_how"))
        self.data["steps"]["agents"] = "done"

    def step_controller(self):
        rows = [r for r in self.data.get("agents") or [] if r.get("usable")]
        if not rows: raise StepFailure(self.T("setup.no_usable_agent"), self.T("setup.no_usable_agent_how"))
        default = rows[0]["name"]
        choices = tuple(r["name"] for r in rows)
        shown = ",".join(f"{i + 1}={r['name']}" for i, r in enumerate(rows))
        raw = self.ask("agent", "controller", "setup.agent_prompt", default=default, choices=(), options=shown)
        raw = raw.strip().lower()
        if raw.isdigit() and 1 <= int(raw) <= len(rows): raw = rows[int(raw) - 1]["name"]
        raw = {"claude code": "claude", "antigravity": "agy"}.get(raw, raw)
        if raw not in choices:
            raise StepFailure(self.T("setup.agent_cannot_use", agent=raw), self.T("setup.agent_cannot_use_how", choices=", ".join(choices)))
        row = next(r for r in rows if r["name"] == raw)
        model = ""
        models = row.get("models") or []
        if models:
            free = [m for m in models if m.get("free") and not m.get("paid")]
            rec = (free or models)[0].get("id")
            model = self.ask("model", "controller", "setup.agent_model_prompt", default=rec, choices=(), agent=row["label"], recommended=rec)
            if model not in {m.get("id") for m in models}:
                raise StepFailure(self.T("setup.model_not_in_list", model=model), self.T("setup.model_not_in_list_how", agent=row["label"]))
        self.data["controller"] = {"agent": raw, "model": model}
        self.data["steps"]["controller"] = "done"

    # ---------- 步骤 4：IM 凭据 ----------
    def json_cmd(self, argv, input_text=None):
        r = self.run_cmd(argv, input_text=input_text)
        if r.returncode: return None, redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip()
        try:
            obj, _end = json.JSONDecoder().raw_decode((r.stdout or "").lstrip())
            return obj, ""
        except (ValueError, TypeError): return None, redact(r.stdout, self.secrets).strip()

    @staticmethod
    def deep_find(obj, names):
        """lark-cli 各版本 JSON 外壳不完全一样：递归找第一个标量键，仍只取 openId/appId 这类明确字段。"""
        wanted = {str(x).lower() for x in names}
        if isinstance(obj, dict):
            for k, v in obj.items():
                if str(k).lower() in wanted and isinstance(v, (str, int, float)): return str(v)
            for v in obj.values():
                got = Wizard.deep_find(v, names)
                if got: return got
        elif isinstance(obj, list):
            for v in obj:
                got = Wizard.deep_find(v, names)
                if got: return got
        return ""

    def feishu_existing_app(self):
        obj, _ = self.json_cmd(["lark-cli", "config", "show"])
        return self.deep_find(obj, ("appId", "app_id"))

    def validate_feishu(self, creds):
        fn = self.im_validator or validate_im
        if fn:
            try:
                return norm_validation(call_validator(fn, "feishu", creds, {"wizard": self}))
            except Exception as e:
                return False, redact(f"{type(e).__name__}: {e}", self.secrets), {}
        if not creds.get("app_secret"):
            r = self.run_cmd(["lark-cli", "api", "GET", "/open-apis/bot/v3/info", "--as", "bot", "--jq", ".data.open_id"], timeout=30)
            if r.returncode or not (r.stdout or "").strip() or "null" in (r.stdout or "").strip().lower():
                return False, redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip(), {}
            return True, "", {"bot_open_id": (r.stdout or "").strip()}
        base = str(creds.get("api_base") or self.env.get("YONTY_SETUP_FEISHU_API") or "https://open.feishu.cn").rstrip("/")
        try:
            body = json.dumps({"app_id": creds["app_id"], "app_secret": creds["app_secret"]}).encode()
            req = urllib.request.Request(base + "/open-apis/auth/v3/tenant_access_token/internal", data=body,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp: tok = json.loads(resp.read().decode())
            if tok.get("code") != 0 or not tok.get("tenant_access_token"):
                return False, str(tok.get("msg") or tok.get("error") or "tenant_access_token rejected"), {}
            req = urllib.request.Request(base + "/open-apis/bot/v3/info", headers={"Authorization": "Bearer " + tok["tenant_access_token"]})
            with urllib.request.urlopen(req, timeout=15) as resp: info = json.loads(resp.read().decode())
            if info.get("code") != 0: return False, str(info.get("msg") or "bot info rejected"), {}
            data = info.get("data") or info.get("bot") or {}
            return True, "", {"bot_open_id": data.get("open_id") or "", "bot_name": data.get("app_name") or data.get("name") or ""}
        except Exception as e:
            return False, f"{type(e).__name__}: {e}", {}

    def configure_feishu(self, creds, existing):
        if creds.get("app_secret"):
            argv = ["lark-cli", "config", "init", "--app-id", creds["app_id"], "--app-secret-stdin", "--brand", "feishu"]
            r = self.run_cmd(argv, input_text=creds["app_secret"] + "\n", timeout=30)
            if r.returncode:
                raise StepFailure(self.T("setup.im_config_failed", im="feishu"), redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip())
            cf = os.path.join(os.path.expanduser(self.env.get("HOME", "~")), ".lark-cli", "config.json")
            try:
                if os.path.exists(cf): os.chmod(cf, 0o600)
            except OSError as e:
                raise StepFailure(self.T("setup.im_config_failed", im="feishu"), self.T("setup.im_config_mode_how", why=f"{type(e).__name__}: {e}")) from e
        obj, _ = self.json_cmd(["lark-cli", "auth", "status", "--json"])
        user = (((obj or {}).get("identities") or {}).get("user") or {})
        if user.get("available") or user.get("openId") or user.get("open_id"):
            return {"owner_open_id": user.get("openId") or user.get("open_id") or "", "owner_name": user.get("userName") or user.get("name") or ""}
        oid = self.deep_find(obj, ("openId", "open_id", "userOpenId", "user_open_id"))
        if oid:
            return {"owner_open_id": oid, "owner_name": self.deep_find(obj, ("userName", "user_name", "name"))}
        return {"owner_open_id": "", "owner_name": "", "user_login_missing": True}

    def validate_wecom(self, creds):
        fn = self.im_validator or validate_im
        if fn:
            try:
                return norm_validation(call_validator(fn, "wecom", creds, {"wizard": self}))
            except Exception as e:
                return False, redact(f"{type(e).__name__}: {e}", self.secrets), {}
        # 真实校验走官方 SDK 的长连接认证。SDK 还没装时先装进用户缓存；这不动实例，也不保存明文以外的状态。
        try:
            node = shutil.which("node", path=self.env.get("PATH")) or "node"
            npm = shutil.which("npm", path=self.env.get("PATH")) or "npm"
            cache = os.path.join(os.path.expanduser(self.env.get("XDG_CACHE_HOME") or os.path.join(self.env.get("HOME", "~"), ".cache")), "yonty-bot", "wecom-sdk")
            sdk = os.path.join(cache, "node_modules", "@wecom", "aibot-node-sdk")
            if not os.path.isdir(sdk):
                os.makedirs(cache, exist_ok=True)
                pkg = os.path.join(cache, "package.json")
                if not os.path.exists(pkg):
                    with open(pkg, "w", encoding="utf-8") as f: json.dump({"private": True, "type": "module", "dependencies": {"@wecom/aibot-node-sdk": "1.0.7"}}, f)
                r = self.run_cmd([npm, "install", "--omit=dev", "--no-audit", "--no-fund"], timeout=180, cwd=cache)
                if r.returncode: return False, redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip(), {}
            fd, tmp = tempfile.mkstemp(prefix="wecom-validate-", suffix=".json", dir=self.tmp.name)
            os.close(fd)
            fsio.write(tmp, json.dumps({"bot_id": creds["bot_id"], "secret": creds["bot_secret"]}), mode=0o600)
            js = os.path.join(cache, "validate-wecom.mjs")
            with open(js, "w", encoding="utf-8") as f:
                f.write("import fs from 'node:fs';\n"
                        "import AiBot from '@wecom/aibot-node-sdk';\n"
                        "const j=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
                        "const ws=new AiBot.WSClient({botId:j.bot_id,secret:j.secret,maxReconnectAttempts:0,logger:{debug(){},info(){},warn(){},error(){}}});\n"
                        "const done=(code,msg)=>{console.log(JSON.stringify({ok:code===0,message:msg||''}));process.exit(code)};\n"
                        "setTimeout(()=>done(2,'timeout'),12000).unref();\n"
                        "ws.on('authenticated',()=>done(0,''));\n"
                        "ws.on('error',e=>done(1,String(e&&e.message||e)));\n")
            r = self.run_cmd([node, js, tmp], timeout=20, cwd=cache)
            line = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
            try: obj = json.loads(line)
            except ValueError: obj = {"ok": r.returncode == 0, "message": redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip()}
            return bool(obj.get("ok")), redact(obj.get("message") or "", self.secrets), {}
        except Exception as e:
            return False, f"{type(e).__name__}: {e}", {}

    def probable_instance_dir(self):
        raw = self.answers.peek("instance_dir", "generate")
        if raw: return os.path.abspath(self.expand(str(raw)))
        return os.path.abspath(os.path.join(os.path.expanduser(self.env.get("HOME", "~")), "work", "mybot"))

    def existing_wecom_credentials(self):
        """重跑时读本实例凭据作缺省。只读不清屏、不外传；peek 不消耗答案。"""
        inst = self.probable_instance_dir()
        cfg = self.read_existing_config(inst)
        path = str(((cfg.get("channels") or {}).get("wecom") or {}).get("credentials") or "")
        if not path: path = os.path.join(inst, "state", "wecom-credentials.json")
        path = os.path.abspath(self.expand(path))
        try:
            with open(path, encoding="utf-8") as f: d = json.load(f)
            return (d if isinstance(d, dict) else {}), path
        except (OSError, ValueError):
            return {}, path

    def step_im(self):
        im = self.ask("im", "im", "setup.im_prompt", default="feishu", choices=("feishu", "wecom")).lower()
        self.data["im"] = {"channel": im, "credentials": {}, "validation": {}, "hints": {}}
        if im == "feishu":
            existing = self.feishu_existing_app()
            app_id = self.ask("app_id", "im", "setup.app_id_prompt", default=existing, channel="feishu")
            reuse = bool(existing and existing == app_id)
            secret = self.answers.get("app_secret", "im", "", "feishu") if not self.interactive else None
            if self.interactive:
                secret = self.secret_input(self.T("setup.app_secret_prompt") + " ")
            if secret is None: secret = ""
            secret = str(secret).strip()
            if not reuse and not secret:
                raise StepFailure(self.T("setup.value_required", field="app_secret"), self.T("setup.app_secret_how"))
            if secret: self.secrets.append(secret)
            creds = {"app_id": app_id, "app_secret": secret, "api_base": self.answers.get("api_base", "im", "", "feishu") or "", "reuse_existing": reuse}
            self.say(self.T("setup.validating", im="feishu"))
            ok, msg, extra = self.validate_feishu(creds)
            msg, extra = redact(msg, self.secrets), redact_obj(extra, self.secrets)
            if isinstance(extra, dict):
                extra.setdefault("bot_open_id", extra.get("open_id") or extra.get("bot_openid") or "")
                extra.setdefault("bot_name", extra.get("app_name") or extra.get("name") or "")
            if not ok: raise StepFailure(self.T("setup.im_invalid", im="feishu", why=msg or self.T("setup.no_detail")), self.T("setup.im_invalid_how", im="feishu"))
            hints = self.configure_feishu(creds, existing)
            creds_public = {"app_id": app_id, "has_new_secret": bool(secret)}
            self.data["im"].update(credentials=creds_public, validation=extra, hints=hints)
            owner_given = (self.answers.peek("owner_open_id", "generate", "feishu") or
                           self.answers.peek("owner_open_id", "im", "feishu") or
                           self.read_existing_config(self.probable_instance_dir()).get("owner_open_id"))
            if hints.get("user_login_missing") and not owner_given:
                raise StepFailure(self.T("setup.user_login_missing"), self.T("setup.user_login_missing_how", command="lark-cli auth login"))
        else:
            old_creds, _old_path = self.existing_wecom_credentials()
            bot_id = self.ask("bot_id", "im", "setup.bot_id_prompt", default=str(old_creds.get("bot_id") or ""), channel="wecom")
            if self.interactive:
                secret = self.secret_input(self.T("setup.bot_secret_prompt") + " ")
            else:
                secret = self.answers.get("bot_secret", "im", "", "wecom")
            secret = str(secret).strip()
            reused = bool(not secret and bot_id == str(old_creds.get("bot_id") or "") and old_creds.get("secret"))
            if reused: secret = str(old_creds.get("secret") or "")
            if not secret: raise StepFailure(self.T("setup.value_required", field="bot_secret"), self.T("setup.bot_secret_how"))
            self.secrets.append(secret)
            self._wecom_secret = secret
            creds = {"bot_id": bot_id, "bot_secret": secret, "secret_reused": reused}
            self.say(self.T("setup.validating", im="wecom"))
            ok, msg, extra = self.validate_wecom(creds)
            msg, extra = redact(msg, self.secrets), redact_obj(extra, self.secrets)
            if not ok: raise StepFailure(self.T("setup.im_invalid", im="wecom", why=msg or self.T("setup.no_detail")), self.T("setup.im_invalid_how", im="wecom"))
            self.data["im"].update(credentials={"bot_id": bot_id, "secret_reused": reused}, validation=extra)
        self.say(self.T("setup.validated", im=im))
        self.data["steps"]["im"] = "done"

    # ---------- 步骤 5：生成实例 ----------
    def read_existing_config(self, inst):
        try:
            with open(os.path.join(inst, "config.json"), encoding="utf-8") as f: d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def make_config(self, inst, vals):
        example = os.path.join(APP, "config.example.json")
        with open(example, encoding="utf-8") as f: base = json.load(f)
        old = self.read_existing_config(inst)
        cfg = copy.deepcopy(old or base)
        cfg.update(name=vals["name"], owner_name=vals["owner_name"], language=self.lang, workdir=vals["workdir"])
        ch = cfg.setdefault("channels", {})
        fs = ch.setdefault("feishu", {}); wx = ch.setdefault("wecom", {})
        fs["enabled"] = self.data["im"]["channel"] == "feishu"
        wx["enabled"] = self.data["im"]["channel"] == "wecom"
        if fs["enabled"]:
            cfg["owner_open_id"] = vals["owner_open_id"]
            cfg["bot_open_id"] = vals["bot_open_id"]
            fs.setdefault("cards", True)
        if wx["enabled"]:
            wx["owner_userid"] = vals["owner_userid"]
            wx["credentials"] = vals["credentials_file"]
        tasks = cfg.setdefault("tasks", {})
        root = str(tasks.get("root") or "")
        if root in ("", "~/work/.bot-tasks"):
            tasks["root"] = os.path.join(vals["workdir"], ".bot-tasks")
        return cfg

    def snapshot(self, inst):
        if not os.path.isdir(inst): return {"exists": False, "entries": set(), "config": None}
        cfg = None
        try:
            with open(os.path.join(inst, "config.json"), "rb") as f: cfg = f.read()
        except OSError: pass
        return {"exists": True, "entries": set(os.listdir(inst)), "config": cfg}

    def rollback_new_files(self, inst, snap):
        if not os.path.isdir(inst): return
        for name in set(os.listdir(inst)) - set(snap.get("entries") or set()):
            p = os.path.join(inst, name)
            try:
                if os.path.isdir(p) and not os.path.islink(p): shutil.rmtree(p)
                else: os.unlink(p)
            except OSError: pass
        cfg = os.path.join(inst, "config.json")
        if snap.get("config") is not None:
            fsio.write(cfg, snap["config"].decode("utf-8", errors="replace"))
        elif not snap.get("entries") and os.path.exists(cfg):
            try: os.unlink(cfg)
            except OSError: pass
        if snap.get("created_root"):
            try: os.rmdir(inst)
            except OSError: pass

    def step_generate(self):
        imd = self.data.get("im") or {}
        channel = imd.get("channel")
        old_default = os.path.join(os.path.expanduser(self.env.get("HOME", "~")), "work", "mybot")
        inst = os.path.abspath(self.expand(self.ask("instance_dir", "generate", "setup.instance_prompt", default=old_default)))
        existing = self.read_existing_config(inst)
        validation = imd.get("validation") or {}
        hints = imd.get("hints") or {}
        bot_name = validation.get("bot_name") or existing.get("name") or ("Assistant" if self.lang == "en" else "小助理")
        owner_name = hints.get("owner_name") or existing.get("owner_name") or self.env.get("USER") or ("Owner" if self.lang == "en" else "主人")
        work_default = os.path.dirname(inst) or os.path.join(os.path.expanduser(self.env.get("HOME", "~")), "work")
        vals = {
            "name": self.ask("name", "generate", "setup.name_prompt", default=bot_name),
            "owner_name": self.ask("owner_name", "generate", "setup.owner_name_prompt", default=owner_name),
            "workdir": os.path.abspath(self.expand(self.ask("workdir", "generate", "setup.workdir_prompt", default=existing.get("workdir") or work_default))),
        }
        if channel == "feishu":
            owner_default = (hints.get("owner_open_id") or existing.get("owner_open_id") or
                             self.answers.peek("owner_open_id", "im", "feishu") or "")
            vals["owner_open_id"] = self.ask("owner_open_id", "generate", "setup.owner_open_id_prompt", default=owner_default)
            vals["bot_open_id"] = self.ask("bot_open_id", "generate", "setup.bot_open_id_prompt", default=validation.get("bot_open_id") or existing.get("bot_open_id") or "")
        else:
            vals["owner_userid"] = self.ask("owner_userid", "generate", "setup.owner_userid_prompt", default=existing.get("channels", {}).get("wecom", {}).get("owner_userid") or "")
            vals["credentials_file"] = os.path.join(inst, "state", "wecom-credentials.json")
        inst_preexisted = os.path.isdir(inst)
        os.makedirs(inst, exist_ok=True)
        os.makedirs(vals["workdir"], exist_ok=True)
        snap = self.snapshot(inst)
        snap["created_root"] = not inst_preexisted
        cfg = self.make_config(inst, vals)
        try:
            if cfg != existing:
                fsio.write_json(os.path.join(inst, "config.json"), cfg, indent=1)
            if channel == "wecom":
                creds = imd.get("credentials") or {}
                secret = self._wecom_secret
                cpath = vals["credentials_file"]
                old_creds = {}
                try:
                    with open(cpath, encoding="utf-8") as f: old_creds = json.load(f) or {}
                    if not isinstance(old_creds, dict): old_creds = {}
                except (OSError, ValueError, AttributeError): pass
                new_creds = {"bot_id": creds.get("bot_id"), "secret": secret}
                if new_creds != {"bot_id": old_creds.get("bot_id"), "secret": old_creds.get("secret")} or not os.path.exists(cpath):
                    os.makedirs(os.path.dirname(cpath), exist_ok=True)
                    fsio.write(cpath, json.dumps(new_creds, ensure_ascii=False), mode=0o600)
                try: os.chmod(cpath, 0o600)
                except OSError: pass
            self.say(self.T("setup.generating"))
            if self.scaffold_runner:
                got = self.scaffold_runner(inst, dict(self.env))
                if isinstance(got, subprocess.CompletedProcess): rc, out, err = got.returncode, got.stdout, got.stderr
                elif isinstance(got, (tuple, list)): rc, out, err = (list(got) + [0, "", ""])[:3]
                else: rc, out, err = int(bool(got) is False), "", ""
            else:
                r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "scaffold.py"), inst], capture_output=True, text=True, env=dict(self.env), timeout=600)
                rc, out, err = r.returncode, r.stdout, r.stderr
            if out: self.say(redact(out, self.secrets).rstrip())
            if rc:
                self.rollback_new_files(inst, snap)
                raise StepFailure(self.T("setup.scaffold_failed", why=redact((err or out or "").strip()[-500:], self.secrets)), self.T("setup.scaffold_failed_how"))
            state = os.path.join(inst, "state")
            os.makedirs(state, exist_ok=True)
            runtime_file = os.path.join(state, "runtime.json")
            try:
                with open(runtime_file, encoding="utf-8") as f: runtime = json.load(f)
                if not isinstance(runtime, dict): runtime = {}
            except (OSError, ValueError): runtime = {}
            ctrl = {"agent": self.data["controller"]["agent"]}
            if self.data["controller"].get("model"): ctrl["model"] = self.data["controller"]["model"]
            if runtime.get("ctrl") != ctrl:
                runtime["ctrl"] = ctrl
                fsio.write_json(runtime_file, runtime, indent=1)
            cat_tmp = os.path.join(self.tmp.name, "agents-models.json")
            cat_file = os.path.join(state, "agents-models.json")
            try:
                with open(cat_tmp, encoding="utf-8") as f: cat = json.load(f)
                if not isinstance(cat, dict): cat = {}
            except (OSError, ValueError): cat = {}
            ctrl_model = self.data["controller"].get("model") or ""
            if ctrl_model:
                cat.setdefault("defaults", {})[self.data["controller"]["agent"]] = {"model": ctrl_model, "effort": "", "ts": time.time()}
            if cat:
                try:
                    with open(cat_file, encoding="utf-8") as f: old_cat = json.load(f)
                    if not isinstance(old_cat, dict): old_cat = {}
                except (OSError, ValueError): old_cat = {}
                if ctrl_model:
                    agent_name = self.data["controller"]["agent"]
                    old_default = ((old_cat.get("defaults") or {}).get(agent_name) or {})
                    if (isinstance(old_default, dict) and old_default.get("model") == ctrl_model
                            and str(old_default.get("effort") or "") == ""):
                        cat.setdefault("defaults", {})[agent_name] = copy.deepcopy(old_default)   # 没改的模型连 ts 都不动
                merged = copy.deepcopy(old_cat)
                merged.setdefault("agents", {}).update(cat.get("agents") or {})
                merged.setdefault("defaults", {}).update(cat.get("defaults") or {})
                if merged != old_cat: fsio.write_json(cat_file, merged, indent=1)
        except KeyboardInterrupt:
            self.rollback_new_files(inst, snap)
            raise
        except StepFailure:
            raise
        except Exception as e:
            self.rollback_new_files(inst, snap)
            raise StepFailure(self.T("setup.generate_error", why=f"{type(e).__name__}: {e}"), self.T("setup.generate_error_how")) from e
        self.data["instance_dir"] = inst
        self.data["config"] = {"path": os.path.join(inst, "config.json"), "workdir": vals["workdir"], "name": vals["name"], "owner_name": vals["owner_name"]}
        self.data["steps"]["generate"] = "done"

    # ---------- 步骤 6：体检 ----------
    def step_health(self):
        inst = self.data.get("instance_dir")
        cfg = self.read_existing_config(inst)
        with open(os.path.join(APP, "deps.json"), encoding="utf-8") as f: manifest = json.load(f)
        miss = upgrade.missing_deps(manifest, cfg, lambda c: self.which(c))
        self.data["health"] = {"missing": miss}
        if miss:
            text = upgrade.deps_text(miss)
            raise StepFailure(self.T("setup.health_missing", missing=text), self.T("setup.health_missing_how"))
        self.say(self.T("setup.health_ok"))
        self.data["steps"]["health"] = "done"

    def step_next(self):
        cfg = self.data.get("config") or {}
        inst = self.data.get("instance_dir") or ""
        channel = self.data.get("im", {}).get("channel") or "feishu"
        hello = "hello" if self.lang == "en" else "在吗"
        lines = [
            self.T("setup.next_title"),
            self.T("setup.next_service", instance=inst),
            self.T("setup.next_send", text=hello, channel=channel),
            self.T("setup.next_commands", init="/projects init " + (cfg.get("workdir") or "~/work") + "/demo-shop Max", tasks="/tasks", status="/status"),
        ]
        self.say("\n".join(lines))
        self.data["next"] = lines
        self.data["steps"]["next"] = "done"

    STEPS = ("language", "agents", "controller", "im", "generate", "health", "next")

    def run_one(self, step):
        fn = {
            "language": self.step_language, "agents": self.step_detect, "controller": self.step_controller,
            "im": self.step_im, "generate": self.step_generate, "health": self.step_health, "next": self.step_next,
        }[step]
        while True:
            try:
                self.say(self.T("setup.step", step=step))
                fn()
                return True
            except StepFailure as e:
                self.say(self.T("setup.step_failed", step=step, why=e.why), error=True)
                if e.how: self.say(self.T("setup.step_fix", how=e.how), error=True)
                if self.interactive:
                    while True:
                        val = self.input(self.T("setup.retry_prompt") + " ").strip().lower()
                        if val in ("", "r", "retry", "y", "重试"): break
                        if val in ("q", "quit", "abort", "放弃"): raise StepAbort()
                        self.say(self.T("setup.bad_choice", choices="r/q"), error=True)
                    continue
                if self.answers.can_retry(step): continue
                self.data["steps"][step] = "failed"
                self.data["failed_step"] = step
                return False

    def run(self):
        try:
            for step in self.STEPS:
                if not self.run_one(step):
                    self.data["ok"] = False
                    self.say(self.T("setup.incomplete", step=step), error=True)
                    return self.data
            self.data["ok"] = True
            self.say(self.T("setup.complete"))
            return self.data
        except KeyboardInterrupt as e:
            self.data["ok"] = False
            self.data["aborted"] = "keyboard"
            self.say(self.T("setup.aborted"), error=True)
            return self.data
        except StepAbort:
            self.data["ok"] = False
            self.data["aborted"] = "user"
            self.say(self.T("setup.aborted"), error=True)
            return self.data
        finally:
            self.close()


def run(answers=None, **kw):
    """给测试和嵌入调用：answers 是 dict；im_validator(channel, creds, context) 可注入本地假 IM。"""
    for alias in ("validator", "im_validate", "validate_im"):
        if alias in kw and "im_validator" not in kw: kw["im_validator"] = kw.pop(alias)
    kw.setdefault("interactive", False)
    wiz = Wizard(answers=answers or {}, **kw)
    return wiz.run()


def main(argv=None, **kw):
    import argparse
    p = argparse.ArgumentParser(description="Yonty Bot setup wizard")
    p.add_argument("--answers", help="JSON object or path to a JSON file")
    ns = p.parse_args(argv)
    try:
        answers = load_answers(ns.answers) if ns.answers else {}
    except ValueError as e:
        print("answers JSON invalid / 答案 JSON 不对: " + str(e), file=sys.stderr)
        return 2
    wiz = Wizard(answers=answers, interactive=not ns.answers, **kw)
    result = wiz.run()
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
