"""IM 探测与引导：飞书/企微凭据读写、联通校验、实例自己的 lark-cli 配置与登录引导。

Input:  scripts/setup.py 注入的 su（门面上的全局名字：fsio、wfpath、validate_im、redact 等），用到时现取
Output: 下面的 IM 校验助手与 WizardImProbeMixin（探测、校验、渠道步骤方法）；setup.py 按 __all__ 绑回
Pos:    scripts/setup.py 拆出来的 IM 探测部件；只放代码不放状态，全局名字都写成 su.X，测试 patch 门面即穿透
"""

def load_im_checker(spec):
    """从 YB_SETUP_IM_CHECK=<py 文件>:<函数名> 装进本地校验函数。只在向导进程里 import，不往源码检出写。"""
    text = str(spec or "").strip()
    if not text: return None
    path, sep, fname = text.rpartition(":")
    if not sep or not su.os.path.isabs(path) or not fname: raise ValueError("YB_SETUP_IM_CHECK must be /abs/file.py:function")
    unique = "_" + str(abs(hash((path, fname)))).replace("-", "")
    mod = su.importlib.util.spec_from_file_location("yb_setup_im_check" + unique, path)
    if not mod or not mod.loader: raise ValueError("YB_SETUP_IM_CHECK module cannot be loaded")
    m = su.importlib.util.module_from_spec(mod)
    mod.loader.exec_module(m)
    fn = getattr(m, fname, None)
    if not callable(fn): raise ValueError("YB_SETUP_IM_CHECK function not found: " + fname)
    return fn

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
        # 验收约定的注入函数是 check(im, 凭据)。带 *args 的夹具也按这个约定调；
        # 只有明确写了第三个位置参数的旧测试注入才补 context。
        argc = 2 if varargs else max(1, min(3, len(positional)))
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

class WizardImProbeMixin:
    """im_probe 部件的方法；全局名字经 su 现取 scripts/setup.py 门面。"""

    def json_cmd(self, argv, input_text=None, env=None):
        r = self.run_cmd(argv, input_text=input_text, env=env)
        if r.returncode: return None, su.redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip()
        try:
            obj, _end = su.json.JSONDecoder().raw_decode((r.stdout or "").lstrip())
            return obj, ""
        except (ValueError, TypeError): return None, su.redact(r.stdout, self.secrets).strip()

    @staticmethod
    def deep_find(obj, names):
        """lark-cli 各版本 JSON 外壳不完全一样：递归找第一个标量键，仍只取 openId/appId 这类明确字段。"""
        wanted = {str(x).lower() for x in names}
        if isinstance(obj, dict):
            for k, v in obj.items():
                if str(k).lower() in wanted and isinstance(v, (str, int, float)): return str(v)
            for v in obj.values():
                got = su.Wizard.deep_find(v, names)
                if got: return got
        elif isinstance(obj, list):
            for v in obj:
                got = su.Wizard.deep_find(v, names)
                if got: return got
        return ""

    def feishu_existing_app(self, inst):
        if self.im_injected(): return ""   # 校验是注入的：不碰 lark-cli
        obj, _ = self.json_cmd(["lark-cli", "config", "show"], env=self.lark_env(inst))
        return self.deep_find(obj, ("appId", "app_id"))

    LARK_ENV = ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")   # lark-cli 认的两个环境变量：配置目录、数据目录（应用密钥的加密文件和主密钥在数据目录里）

    def lark_dirs(self, inst):
        """实例自己的 lark-cli 配置目录、数据目录（都在实例 state/lark-cli/ 下）。实例带着它自己这一份，用户级的 ~/.lark-cli 不读、不写：
        用户本机的 lark-cli 可能正给别的应用用着。两个环境变量指过去后 lark-cli 把缺的目录自己建出来（0700）。"""
        d = su.os.path.join(inst, "state", "lark-cli")
        return su.os.path.join(d, "config"), su.os.path.join(d, "data")

    def lark_env(self, inst):
        return dict(zip(self.LARK_ENV, self.lark_dirs(inst)))

    def im_injected(self):
        """IM 校验是注入的（测试开关：im_validator 参数、YB_SETUP_IM_CHECK、validate_im 替身）：凭据由它验，向导不起 lark-cli、不触达真 IM 的接口。"""
        return callable(self.im_validator) or su.validate_im is not None

    def validate_feishu(self, creds, inst=""):
        fn = self.im_validator or su.validate_im
        if self.im_checker_error and not fn: return False, self.im_checker_error, {}
        if fn:
            try:
                return su.norm_validation(su.call_validator(fn, "feishu", creds, {"wizard": self}))
            except Exception as e:
                return False, su.redact(su.plain_error(e), self.secrets), {}
        if not creds.get("app_secret"):
            r = self.run_cmd(["lark-cli", "api", "GET", "/open-apis/bot/v3/info", "--as", "bot", "--jq", ".data.open_id"], timeout=30, env=self.lark_env(inst))
            if r.returncode or not (r.stdout or "").strip() or "null" in (r.stdout or "").strip().lower():
                return False, su.redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip(), {}
            return True, "", {"bot_open_id": (r.stdout or "").strip()}
        base = str(creds.get("api_base") or self.env.get("YONTY_SETUP_FEISHU_API") or "https://open.feishu.cn").rstrip("/")
        try:
            body = su.json.dumps({"app_id": creds["app_id"], "app_secret": creds["app_secret"]}).encode()
            req = su.urllib.request.Request(base + "/open-apis/auth/v3/tenant_access_token/internal", data=body,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with su.urllib.request.urlopen(req, timeout=15) as resp: tok = su.json.loads(resp.read().decode())
            if tok.get("code") != 0 or not tok.get("tenant_access_token"):
                return False, str(tok.get("msg") or tok.get("error") or "tenant_access_token rejected"), {}
            req = su.urllib.request.Request(base + "/open-apis/bot/v3/info", headers={"Authorization": "Bearer " + tok["tenant_access_token"]})
            with su.urllib.request.urlopen(req, timeout=15) as resp: info = su.json.loads(resp.read().decode())
            if info.get("code") != 0: return False, str(info.get("msg") or "bot info rejected"), {}
            data = info.get("data") or info.get("bot") or {}
            return True, "", {"bot_open_id": data.get("open_id") or "", "bot_name": data.get("app_name") or data.get("name") or ""}
        except Exception as e:
            return False, su.plain_error(e), {}

    def read_feishu_user(self, inst):
        """主人的用户登录态：从实例自己那份 lark-cli 配置里读（老实例、新实例里主人还没登过就是没有）。"""
        if self.im_injected(): return {"owner_open_id": "", "owner_name": "", "user_login_missing": True}   # 校验是注入的：不碰 lark-cli
        obj, _ = self.json_cmd(["lark-cli", "auth", "status", "--json"], env=self.lark_env(inst))
        user = (((obj or {}).get("identities") or {}).get("user") or {})
        if user.get("available") or user.get("openId") or user.get("open_id"):
            return {"owner_open_id": user.get("openId") or user.get("open_id") or "", "owner_name": user.get("userName") or user.get("name") or ""}
        oid = self.deep_find(obj, ("openId", "open_id", "userOpenId", "user_open_id"))
        if oid:
            return {"owner_open_id": oid, "owner_name": self.deep_find(obj, ("userName", "user_name", "name"))}
        return {"owner_open_id": "", "owner_name": "", "user_login_missing": True}

    def configure_feishu(self, creds, inst):
        """飞书的应用配置写进实例自己的 lark-cli 目录（state/lark-cli/，两个环境变量指过去），用户级的 ~/.lark-cli 不读不写。
        只在换入之后调（它和凭据文件一样带着密钥，不进暂存目录）。重跑沿用原 secret、实例里已经有这一份时不重写；
        实例里还没有（老实例的 lark-cli 配置在用户级；或者上次没写成）才用沿用的 secret 补写——这就是老实例的迁移，用户级的文件不动。
        IM 校验是注入的就不碰 lark-cli。"""
        if self.im_injected(): return dict((self.data.get("im") or {}).get("hints") or {})
        have = su.os.path.exists(su.os.path.join(self.lark_dirs(inst)[0], "config.json"))
        if creds.get("app_secret") and not (creds.get("secret_reused") and have):
            argv = ["lark-cli", "config", "init", "--app-id", creds["app_id"], "--app-secret-stdin", "--brand", "feishu"]
            r = self.run_cmd(argv, input_text=creds["app_secret"] + "\n", timeout=30, env=self.lark_env(inst))
            if r.returncode:
                raise su.StepFailure(self.T("setup.im_config_failed", im="feishu"), su.redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip())
            try:
                cf = su.os.path.join(self.lark_dirs(inst)[0], "config.json")
                if su.os.path.exists(cf): su.os.chmod(cf, 0o600)
            except OSError as e:
                raise su.StepFailure(self.T("setup.im_config_failed", im="feishu"), self.T("setup.im_config_mode_how", why=su.plain_error(e))) from e
        return self.read_feishu_user(inst)

    def lark_login_command(self, inst):
        config_dir, data_dir = self.lark_dirs(inst)
        return f"LARKSUITE_CLI_CONFIG_DIR={config_dir} LARKSUITE_CLI_DATA_DIR={data_dir} lark-cli auth login"

    def note_lark_login(self, inst, hints):
        """实例有了自己的 lark-cli 配置、里面还没有主人的用户登录态：说清怎么在实例这一份里登一次（老实例迁移过来也要再登一次）。"""
        if hints.get("owner_open_id") or not su.os.path.exists(su.os.path.join(self.lark_dirs(inst)[0], "config.json")): return
        self.say(self.T("setup.user_login_missing"))
        self.say(self.T("setup.user_login_missing_how", command=self.lark_login_command(inst)))

    def validate_wecom(self, creds):
        fn = self.im_validator or su.validate_im
        if self.im_checker_error and not fn: return False, self.im_checker_error, {}
        if fn:
            try:
                return su.norm_validation(su.call_validator(fn, "wecom", creds, {"wizard": self}))
            except Exception as e:
                return False, su.redact(su.plain_error(e), self.secrets), {}
        # 真实校验走官方 SDK 的长连接认证。SDK 还没装时先装进用户缓存；这不动实例，也不保存明文以外的状态。
        try:
            node = su.shutil.which("node", path=self.env.get("PATH")) or "node"
            npm = su.shutil.which("npm", path=self.env.get("PATH")) or "npm"
            cache = su.os.path.join(su.os.path.expanduser(self.env.get("XDG_CACHE_HOME") or su.os.path.join(self.env.get("HOME", "~"), ".cache")), "yonty-bot", "wecom-sdk")
            sdk = su.os.path.join(cache, "node_modules", "@wecom", "aibot-node-sdk")
            if not su.os.path.isdir(sdk):
                su.os.makedirs(cache, exist_ok=True)
                pkg = su.os.path.join(cache, "package.json")
                if not su.os.path.exists(pkg):
                    with open(pkg, "w", encoding="utf-8") as f: su.json.dump({"private": True, "type": "module", "dependencies": {"@wecom/aibot-node-sdk": "1.0.7"}}, f)
                r = self.run_cmd([npm, "install", "--omit=dev", "--no-audit", "--no-fund"], timeout=180, cwd=cache)
                if r.returncode: return False, su.redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip(), {}
            payload = su.json.dumps({"bot_id": creds["bot_id"], "secret": creds["bot_secret"]}).encode()
            fd, other_end, secret_path = None, None, ""
            if hasattr(su.os, "memfd_create"):
                fd = su.os.memfd_create("yb-wecom-validate")
                su.os.write(fd, payload); su.os.lseek(fd, 0, su.os.SEEK_SET); su.os.fchmod(fd, 0o600)
                secret_path = f"/proc/self/fd/{fd}"
            else:   # 没有 memfd 的系统用管道：凭据只过内存，不落盘
                fd, other_end = su.os.pipe()
                su.os.write(other_end, payload); su.os.close(other_end); other_end = None
                secret_path = f"/dev/fd/{fd}"
            su.os.set_inheritable(fd, True)
            js = su.os.path.join(cache, "validate-wecom.mjs")
            with open(js, "w", encoding="utf-8") as f:
                f.write("import fs from 'node:fs';\n"
                        "import AiBot from '@wecom/aibot-node-sdk';\n"
                        "const j=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
                        "const ws=new AiBot.WSClient({botId:j.bot_id,secret:j.secret,maxReconnectAttempts:0,logger:{debug(){},info(){},warn(){},error(){}}});\n"
                        "const done=(code,msg)=>{console.log(JSON.stringify({ok:code===0,message:msg||''}));process.exit(code)};\n"
                        "setTimeout(()=>done(2,'timeout'),12000).unref();\n"
                        "ws.on('authenticated',()=>done(0,''));\n"
                        "ws.on('error',e=>done(1,String(e&&e.message||e)));\n")
            try: r = self.run_cmd([node, js, secret_path], timeout=20, cwd=cache, pass_fds=(fd,))
            finally:
                su.os.close(fd)
                if other_end is not None: su.os.close(other_end)
            line = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
            try: obj = su.json.loads(line)
            except ValueError: obj = {"ok": r.returncode == 0, "message": su.redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip()}
            return bool(obj.get("ok")), su.redact(obj.get("message") or "", self.secrets), {}
        except Exception as e:
            return False, su.plain_error(e), {}

    @staticmethod
    def credential_path(inst, channel, cfg=None):
        if channel == "wecom":
            path = str((((cfg or {}).get("channels") or {}).get("wecom") or {}).get("credentials") or "")
            if path and su.os.path.isabs(path): return path
            if path and path not in ("wecom-cli",): return su.os.path.join(inst, path)
            return su.os.path.join(inst, "state", "wecom-credentials.json")
        return su.os.path.join(inst, "state", "feishu-credentials.json")

    def existing_wecom_credentials(self, inst=None, cfg=None):
        """重跑时读本实例凭据作缺省。只读不清屏、不外传。"""
        inst = inst or self.data.get("instance_dir") or self.probable_instance_dir()
        cfg = self.read_existing_config(inst) if cfg is None else cfg
        path = su.os.path.abspath(self.expand(self.credential_path(inst, "wecom", cfg)))
        return self.read_json(path), path

    def existing_feishu_credentials(self, inst=None, cfg=None):
        inst = inst or self.data.get("instance_dir") or self.probable_instance_dir()
        cfg = self.read_existing_config(inst) if cfg is None else cfg
        path = su.os.path.abspath(self.expand(self.credential_path(inst, "feishu", cfg)))
        return self.read_json(path), path

    def show_failed_step(self, step, why, how=""):
        self.say(self.T("setup.step_failed", step=step, why=why), error=True)
        if how: self.say(self.T("setup.step_fix", how=how), error=True)

    def secret_value(self, field, step, prompt_key, channel, old_secret, ident, old_ident):
        """取一份 secret：交互式不回显；留空且仍是同一个应用/机器人时沿用旧值。返回 (secret, reused)。"""
        if self.interactive:
            secret = self.readline(self.T(prompt_key) + " ", secret=True)
        else:
            got = self.answers.get(field, step, su.MISSING, channel)
            secret = "" if got is su.MISSING else got
        secret = str(secret or "").strip()
        reused = bool(old_secret and secret == old_secret and str(ident) == str(old_ident))
        if not secret and old_secret and str(ident) == str(old_ident):
            secret, reused = str(old_secret), True
        return secret, reused

    def retry_im_or_raise(self, why, how):
        if self.interactive or self.answers.can_retry("im"):
            self.show_failed_step("im", why, how)
            return True
        raise su.StepFailure(why, how)

    def step_im(self):
        # 前三问的顺序固定是语言、主控、IM；实例目录在 IM 后面问。交互式重跑自定义目录时，
        # 这一格还不知道实例在哪：空回车先记成“没明说”，问完实例目录再接上那份实例的渠道现值。
        probe = self.read_existing_config(self.probable_instance_dir())
        probe_channel = self.existing_channel(probe)
        default_im = probe_channel or "feishu"
        shown_default = default_im if (probe_channel or not self.interactive) else self.T("setup.im_default_unknown")
        im = self.ask("im", "im", "setup.im_prompt", default=default_im, choices=("feishu", "wecom"), shown_default=shown_default).lower()
        im_explicit = self.was_explicit("im", "im")
        inst = self.ask_instance()
        existing = self.data.get("existing_config") or self.read_existing_config(inst)
        if not im_explicit and self.data.get("existing_channel"):
            im = self.data["existing_channel"]
        self.data["im"] = {"channel": im, "credentials": {}, "validation": {}, "hints": {}, "explicit": im_explicit}
        if im == "feishu":
            old_creds, _old_path = self.existing_feishu_credentials(inst, existing)
            lark_app = self.feishu_existing_app(inst)
            old_app = str(old_creds.get("app_id") or lark_app or "")
            old_secret = str(old_creds.get("app_secret") or old_creds.get("secret") or "")
            while True:
                app_id = self.ask("app_id", "im", "setup.app_id_prompt", default=old_app, channel="feishu")
                secret, reused = self.secret_value("app_secret", "im", "setup.app_secret_prompt", "feishu", old_secret, app_id, old_app)
                if not secret:
                    why = self.T("setup.value_required", field="app_secret")
                    if self.retry_im_or_raise(why, self.T("setup.app_secret_how")): continue
                if secret not in self.secrets: self.secrets.append(secret)
                creds = {"app_id": app_id, "app_secret": secret, "api_base": self.answers.get("api_base", "im", "", "feishu") or "",
                         "reuse_existing": bool(lark_app and lark_app == app_id), "secret_reused": reused}
                self.say(self.T("setup.validating", im="feishu"))
                ok, msg, extra = self.validate_feishu(creds, inst)
                msg, extra = su.redact(msg, self.secrets), su.redact_obj(extra, self.secrets)
                if ok: break
                why = self.T("setup.im_invalid", im="feishu", why=msg or self.T("setup.no_detail"))
                if not self.retry_im_or_raise(why, self.T("setup.im_invalid_how", im="feishu")): raise AssertionError("unreachable")
            if isinstance(extra, dict):
                extra.setdefault("bot_open_id", extra.get("open_id") or extra.get("bot_openid") or "")
                extra.setdefault("bot_name", extra.get("app_name") or extra.get("name") or "")
            hints = self.read_feishu_user(inst)
            self._feishu_secret = secret
            self._feishu_creds = dict(creds)
            creds_public = {"app_id": app_id, "secret_reused": reused}
            self.data["im"].update(credentials=creds_public, validation=extra if isinstance(extra, dict) else {}, hints=hints)
        else:
            old_creds, _old_path = self.existing_wecom_credentials(inst, existing)
            old_id = str(old_creds.get("bot_id") or "")
            old_secret = str(old_creds.get("secret") or old_creds.get("bot_secret") or "")
            while True:
                bot_id = self.ask("bot_id", "im", "setup.bot_id_prompt", default=old_id, channel="wecom")
                secret, reused = self.secret_value("bot_secret", "im", "setup.bot_secret_prompt", "wecom", old_secret, bot_id, old_id)
                if not secret:
                    why = self.T("setup.value_required", field="bot_secret")
                    if self.retry_im_or_raise(why, self.T("setup.bot_secret_how")): continue
                if secret not in self.secrets: self.secrets.append(secret)
                self._wecom_secret = secret
                creds = {"bot_id": bot_id, "bot_secret": secret, "secret_reused": reused}
                self.say(self.T("setup.validating", im="wecom"))
                ok, msg, extra = self.validate_wecom(creds)
                msg, extra = su.redact(msg, self.secrets), su.redact_obj(extra, self.secrets)
                if ok: break
                why = self.T("setup.im_invalid", im="wecom", why=msg or self.T("setup.no_detail"))
                if not self.retry_im_or_raise(why, self.T("setup.im_invalid_how", im="wecom")): raise AssertionError("unreachable")
            self.data["im"].update(credentials={"bot_id": bot_id, "secret_reused": reused}, validation=extra if isinstance(extra, dict) else {})
        self.say(self.T("setup.validated", im=im))
        self.data["steps"]["im"] = "done"

__all__ = ['load_im_checker', 'call_validator', 'norm_validation', 'WizardImProbeMixin']
