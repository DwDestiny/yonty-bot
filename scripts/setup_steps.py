"""向导步骤编排：语言/智能体发现/主控模型/实例目录与配置取舍，以及整套步骤的运行与收尾。

Input:  scripts/setup.py 注入的 su（门面上的全局名字：agents、fsio、sysreq、Wizard 等），用到时现取
Output: WizardStepsMixin（步骤与运行方法）；setup.py 按 __all__ 绑回，Wizard 经 MRO 组合
Pos:    scripts/setup.py 拆出来的步骤编排部件；只放代码不放状态，全局名字都写成 su.X，测试 patch 门面即穿透
"""

class WizardStepsMixin:
    """steps 部件的方法；全局名字经 su 现取 scripts/setup.py 门面。"""

    def existing_channel(self, cfg):
        if not cfg: return ""
        ch = cfg.get("channels") or {}
        fs = bool((ch.get("feishu") or {}).get("enabled", True))
        wx = bool((ch.get("wecom") or {}).get("enabled", False))
        if fs: return "feishu"
        if wx: return "wecom"
        return ""

    def existing_controller(self, inst, cfg):
        runtime = self.read_json(su.os.path.join(inst, "state", "runtime.json"))
        catalog = self.read_json(su.os.path.join(inst, "state", "agents-models.json"))
        agent = str(((cfg.get("tasks") or {}).get("default_agent") or ((runtime.get("ctrl") or {}).get("agent")) or catalog.get("default_agent") or ""))
        model = str(((runtime.get("ctrl") or {}).get("model") or (((catalog.get("defaults") or {}).get(agent) or {}).get("model") or ""))) if agent else ""
        return agent, model

    def adopt_existing_defaults(self, inst, existing):
        if not existing: return
        if not self.was_explicit("language", "language") and existing.get("language") in ("zh", "en"):
            self.lang = existing["language"]; self.data["language"] = self.lang
        ctrl = self.data.get("controller")
        if ctrl:
            rows = [r for r in self.data.get("agents") or [] if r.get("usable")]
            old_agent, old_model = self.existing_controller(inst, existing)
            if not ctrl.get("agent_explicit") and old_agent in {r["name"] for r in rows}:
                ctrl["agent"] = old_agent
            row = next((r for r in rows if r["name"] == ctrl.get("agent")), None)
            models = row.get("models") if row else []
            ids = {m.get("id") for m in models or []}
            if models and not ctrl.get("model_explicit"):
                ctrl["model"] = old_model if old_model in ids else ctrl.get("model", "")
        self.data["existing_channel"] = self.existing_channel(existing)

    def ask_instance(self):
        """实例目录是重跑现值的钥匙；交互式里在填凭据前问，空回车才接得上旧实例。"""
        if self.data.get("instance_dir"): return self.data["instance_dir"]
        old_default = su.os.path.join(su.os.path.expanduser(self.env.get("HOME", "~")), "work", "mybot")
        inst = su.os.path.abspath(self.expand(self.ask("instance_dir", "generate", "setup.instance_prompt", default=old_default)))
        self.validate_instance_dir(inst)
        self.data["instance_dir"] = inst
        existing = self.read_existing_config(inst)
        self.data["existing_config"] = existing
        self.adopt_existing_defaults(inst, existing)
        return inst

    @staticmethod
    def path_list_answer(value):
        """add_dirs 的答案归一成 config.json 的字符串列表；字符串写法沿用英文逗号分隔。"""
        if isinstance(value, list): return [str(x).strip() for x in value if str(x).strip()]
        return [x.strip() for x in str(value).split(",") if x.strip()]

    @staticmethod
    def search_roots_answer(value):
        """search_roots 的答案归一成 config.json 的对象列表；字符串写法只给根目录，exclude 为空。"""
        if isinstance(value, list):
            out = []
            for item in value:
                row = su.copy.deepcopy(item)
                row["root"] = str(row.get("root") or "").strip()
                row["exclude"] = [str(x).strip() for x in row.get("exclude", []) if str(x).strip()]
                out.append(row)
            return out
        return [{"root": x.strip(), "exclude": []} for x in str(value).split(",") if x.strip()]

    def make_config(self, inst, vals):
        example = su.os.path.join(su.APP, "config.example.json")
        with open(example, encoding="utf-8") as f: base = su.json.load(f)
        old = self.read_existing_config(inst)
        cfg = su.copy.deepcopy(old or base)
        cfg.update(name=vals["name"], owner_name=vals["owner_name"], language=self.lang, workdir=vals["workdir"])
        ch = cfg.setdefault("channels", {})
        fs = ch.setdefault("feishu", {}); wx = ch.setdefault("wecom", {})
        if old:
            fs["enabled"] = bool(fs.get("enabled", True)) or self.data["im"]["channel"] == "feishu"
            wx["enabled"] = bool(wx.get("enabled", False)) or self.data["im"]["channel"] == "wecom"
        else:
            fs["enabled"] = self.data["im"]["channel"] == "feishu"
            wx["enabled"] = self.data["im"]["channel"] == "wecom"
        if self.data["im"]["channel"] == "feishu":
            cfg["owner_open_id"] = vals["owner_open_id"]
            cfg["bot_open_id"] = vals["bot_open_id"]
            fs.setdefault("cards", True)
        if self.data["im"]["channel"] == "wecom":
            wx["owner_userid"] = vals["owner_userid"]
            wx["credentials"] = vals["credentials_file"]
        add_dirs = self.answers.get("add_dirs", "generate", su.MISSING)
        if add_dirs is not su.MISSING:
            cfg["add_dirs"] = self.path_list_answer(add_dirs)
        roots = self.answers.get("search_roots", "generate", su.MISSING)
        if roots is not su.MISSING:
            cfg.setdefault("private", {})["search_roots"] = self.search_roots_answer(roots)
        tasks = cfg.setdefault("tasks", {})
        tasks["default_agent"] = (self.data.get("controller") or {}).get("agent") or tasks.get("default_agent") or "claude"
        root = str(tasks.get("root") or "")
        if root in ("", "~/work/.bot-tasks"):
            tasks["root"] = su.os.path.join(vals["workdir"], ".bot-tasks")
        return cfg

    def default_workdir(self, inst, existing):
        if existing.get("workdir"): return str(existing["workdir"])
        parent = su.os.path.dirname(inst)
        sibling = su.os.path.join(su.os.path.dirname(parent), "work") if parent else ""
        if sibling and su.os.path.isdir(sibling): return sibling
        return parent or su.os.path.join(su.os.path.expanduser(self.env.get("HOME", "~")), "work")

    def load_agents(self):
        agents = su.load_app("agents", str(id(self)))
        cat = su.os.path.join(self.tmp.name, "agents-models.json")
        agents._cat_path = lambda: cat   # 向导还没实例：清单缓存只放在本次临时目录，发现逻辑本身不复制
        agents.PROBE_TIMEOUT = min(getattr(agents, "PROBE_TIMEOUT", 30), 8)
        return agents

    def localized_agent_why(self, info):
        """agents.py 面向运行实例默认中文；向导按自己选的语言重写状态类原因，外部 CLI 的原文尾巴仍原样保留。"""
        status = str(info.get("status") or "")
        if status == "not_installed": return self.T("setup.agent_not_installed", bin=info.get("name") or "")
        if status == "not_logged_in": return self.T("setup.agent_not_logged_in")
        if status == "login_unknown": return self.T("setup.agent_login_unknown")
        if status == "not_configured": return self.T("setup.agent_not_configured")
        if status == "missing_config": return self.T("setup.agent_missing_config", missing=", ".join(info.get("missing") or []))
        if status == "no_model": return self.T("setup.agent_no_model")
        if status == "not_ready": return self.T("setup.agent_not_ready")
        if status == "config_error": return self.T("setup.agent_config_error")
        return str(info.get("why") or "")

    @staticmethod
    def auth_state(agents, program, lang=""):
        """<程序> auth status 的登录判定，跟 app/agents.py 同一个口径（agents.auth_probe）：JSON 优先（Claude Code 给 {"loggedIn": true}），
        文本兜底（首行 Logged in / Signed in）。返回 (True 已登录 / False 没登录 / None 看不出, 原文, 程序起不来的原因)。
        看不出只表示这家没有这个只读命令或输出格式认不出：不算没登录，支持自动发现的还能用模型清单佐证，其余的说“看不出登录状态”。
        程序起不来（找不到、没有执行权限、一起就报错退出）时原因是按向导语言写的一句“<程序> 起不来：…”，这一行照它说。"""
        return agents.auth_probe([program, "auth", "status"], timeout=8, lang=lang)

    def detect_agents(self):
        agents = self.load_agents()
        rows = []
        old_env = {k: su.os.environ.get(k) for k in ("PATH", "HOME")}
        for k in old_env:
            if self.env.get(k): su.os.environ[k] = self.env[k]
        try:
            for name in agents.AGENTS:
                cls = agents.AGENTS[name]
                confsrc = {"agents": {}}
                try:
                    info = agents.profile(confsrc, name, probe=True, probe_configured=True, wait_probe=True, bootstrap=True)
                except Exception as e:
                    info = {"installed": False, "status": "unusable", "why": su.plain_error(e), "catalog": {}, "models": [], "program": ""}
                entry = info.get("catalog") or {}
                program = info.get("program") or agents._exe(agents._deps_bin(name))
                installed = bool(program)
                login, auth_text, cannot_start = (None, "", "")
                if installed: login, auth_text, cannot_start = self.auth_state(agents, program, self.lang)
                models = list(info.get("models") or entry.get("models") or [])
                why, usable = "", False
                if not installed:
                    why = self.T("setup.agent_not_installed", bin=agents._deps_bin(name))
                    if self.no_exec_on_path(agents._deps_bin(name)):   # 文件在、只是没有执行权限：不是没装，说程序起不来
                        why = self.T("agents.cannot_start", cmd=agents._deps_bin(name), why=self.T("agents.cannot_start.no_exec"))
                elif login is False:
                    why = self.T("setup.agent_not_logged_in")
                elif cannot_start and getattr(cls, "discover", False) and entry.get("cannot_start") and not (entry.get("ok") and models):
                    # 这家靠 auth status 判可用（Devin），程序起不来：说清是哪一种，不说“看不出登录状态”（那是回答认不出才说的）
                    usable = False
                    why = cannot_start
                elif getattr(cls, "builtin", False):
                    usable = login is True
                    if not usable: why = cannot_start or self.localized_agent_why(dict(info, status="not_logged_in" if login is False else "login_unknown"))
                elif getattr(cls, "discover", False):
                    # auth status 不明（None）时，自动发现的模型清单成功也能证明这家可用；明确 Not logged in 已在上面挡住。
                    usable = bool(entry.get("ok") and models)
                    if not usable:
                        if not entry.get("ok"):
                            tail = str(entry.get("error") or "").strip()
                            if entry.get("login_unknown"):   # auth status 的输出认不出：说看不出，不说没登录
                                why = self.T("setup.agent_login_unknown") + ("：" + tail if tail else "")
                            else:
                                why = self.localized_agent_why(info) or str(entry.get("error") or self.T("setup.agent_unusable"))
                        elif not models:
                            why = self.T("setup.agent_no_model")
                        else:
                            why = self.T("setup.agent_unusable")
                else:
                    # pi、zcode 没有足够的一次性自动配置信息；装好登录也只报告状态，不让新用户选成一个跑不起来的主控。
                    why = self.T("setup.agent_not_configured")
                rows.append({"name": name, "label": getattr(cls, "label", name), "installed": installed,
                             "login": login, "usable": usable, "status": info.get("status") or "", "why": why,
                             "models": models, "efforts": list(info.get("efforts") or []),
                             "program": program or "", "auth": auth_text})
        finally:
            for k, v in old_env.items():
                if v is None: su.os.environ.pop(k, None)
                else: su.os.environ[k] = v
        return rows

    LOGIN_COMMANDS = {
        "claude": "claude auth login",
        "agy": "agy auth login",
        "devin": "devin auth login",
        "pi": "pi auth login",
        "zcode": "zcode auth login",
    }

    def agent_install_hint(self, name):
        """deps.json 里这家 Agent 的安装命令或文档指引；有双语登记的按向导语言取，没有就空串。"""
        try: return self.T("deps." + name + ".install")
        except KeyError: pass
        try:
            with open(su.os.path.join(su.APP, "deps.json"), encoding="utf-8") as f: rows = su.json.load(f)
        except (OSError, ValueError): return ""
        return str(next((r.get("install") for r in rows if isinstance(r, dict) and r.get("agent") == name and r.get("install")), ""))

    def step_detect(self):
        rows = self.detect_agents()
        self.data["agents"] = rows
        self.say(self.T("setup.detect_title"))
        for row in rows:
            state = self.T("setup.agent_usable") if row["usable"] else self.T("setup.agent_not_usable")
            why = "" if row["usable"] else " — " + (row["why"] or row["status"] or self.T("setup.agent_unusable"))
            self.say(self.T("setup.agent_line", label=row["label"], name=row["name"], state=state, why=why))
            if not row["installed"] and (install := self.agent_install_hint(row["name"])):
                self.say(self.T("setup.agent_install_hint", install=install))
            if not row["usable"] and row["installed"] and row["login"] is False:
                self.say(self.T("setup.agent_login_command", command=self.LOGIN_COMMANDS.get(row["name"], row["name"] + " auth login")))
        if not any(r["usable"] for r in rows):
            raise su.StepFailure(self.T("setup.no_usable_agent"), self.T("setup.no_usable_agent_how"))
        self.data["steps"]["agents"] = "done"

    def step_controller(self):
        rows = [r for r in self.data.get("agents") or [] if r.get("usable")]
        if not rows: raise su.StepFailure(self.T("setup.no_usable_agent"), self.T("setup.no_usable_agent_how"))
        default = rows[0]["name"]
        choices = tuple(r["name"] for r in rows)
        shown = ",".join(f"{i + 1}={r['name']}" for i, r in enumerate(rows))
        prompt = self.T("setup.agent_prompt", default=default, options=shown)

        def norm(raw):
            raw = str(raw or "").strip().lower()
            if raw.isdigit() and 1 <= int(raw) <= len(rows): raw = rows[int(raw) - 1]["name"]
            return {"claude code": "claude", "antigravity": "agy"}.get(raw, raw)

        typed = ""
        if self.interactive:
            while True:
                # 回车才是“用缺省”；明确输入的名字恰好等于清单缺省（比如 claude）也算明说，后面不被实例现值盖掉。
                typed = str(self.readline(prompt + " ") or "").strip()
                raw = norm(typed or default)
                if raw in choices: break
                self.say(self.T("setup.agent_cannot_use", agent=raw), error=True)
                self.say(self.T("setup.agent_cannot_use_how", choices=", ".join(choices)), error=True)
        else:
            raw = self.answers.get("agent", "controller", su.MISSING)
            if raw is su.MISSING or not str(raw).strip(): raw = default
            raw = norm(raw)
            if raw not in choices:
                raise su.StepFailure(self.T("setup.agent_cannot_use", agent=raw), self.T("setup.agent_cannot_use_how", choices=", ".join(choices)))
        row = next(r for r in rows if r["name"] == raw)
        model = ""
        models = row.get("models") or []
        model_explicit = False
        if models:
            free = [m for m in models if m.get("free") and not m.get("paid")]
            rec = (free or models)[0].get("id")
            got = self.answers.get("model", "controller", su.MISSING, raw) if not self.interactive else su.MISSING
            model_explicit = got is not su.MISSING and bool(str(got).strip())
            model = str(got if model_explicit else rec).strip()
            if model not in {m.get("id") for m in models}:
                raise su.StepFailure(self.T("setup.model_not_in_list", model=model), self.T("setup.model_not_in_list_how", agent=row["label"]))
            self.say(self.T("setup.agent_model_chosen", agent=row["label"], model=model))
        agent_explicit = bool(typed) if self.interactive else bool(self.answers.peek("agent", "controller"))
        self.data["controller"] = {"agent": raw, "model": model, "agent_explicit": agent_explicit, "model_explicit": model_explicit}
        self.data["steps"]["controller"] = "done"

    STEPS = ("language", "agents", "controller", "im", "generate", "health", "next")

    def run_one(self, step):
        fn = {
            "language": self.step_language, "agents": self.step_detect, "controller": self.step_controller,
            "im": self.step_im, "generate": self.step_generate, "health": self.step_health, "next": self.step_next,
        }[step]
        while True:
            try:
                self.say(su.tr(self.locale_lang() if step == "language" else self.lang, "setup.step", step=step))   # 问语言那一步还没定语言：横幅按系统语言显示
                fn()
                return True
            except su.StepFailure as e:
                self.say(self.T("setup.step_failed", step=step, why=e.why), error=True)
                if e.how: self.say(self.T("setup.step_fix", how=e.how), error=True)
                if self.interactive:
                    self.confirm_continue(step)
                    continue
                if self.answers.can_retry(step): continue
                self.data["steps"][step] = "failed"
                self.data["failed_step"] = step
                return False

    def say_unchanged(self):
        """中止时说清留下了什么：该撤的都撤了就是什么都没改；有没写回的，指向上面的回滚提示。"""
        key = "setup.abort_rollback_incomplete" if self.rollback_left else "setup.abort_unchanged"
        self.say(self.T(key), error=True)

    def run(self):
        old_hup = su.MISSING
        if hasattr(su.signal, "SIGHUP"):
            def hup(_sig, _frame): raise KeyboardInterrupt()
            try: old_hup = su.signal.signal(su.signal.SIGHUP, hup)
            except (ValueError, OSError): old_hup = su.MISSING
        try:
            for step in self.STEPS:
                if not self.run_one(step):
                    self.data["ok"] = False
                    self.say(self.T("setup.incomplete", step=step), error=True)
                    return self.data
            self.data["ok"] = True
            self.say(self.T("setup.complete"))
            return self.data
        except KeyboardInterrupt:
            self.data["ok"] = False
            self.data["aborted"] = "keyboard"
            self.say(self.T("setup.aborted"), error=True)
            self.say_unchanged()
            return self.data
        except su.StepAbort as e:
            self.data["ok"] = False
            self.data["aborted"] = "eof" if getattr(e, "reason", "") == "eof" else "user"
            key = "setup.input_eof" if getattr(e, "reason", "") == "eof" else "setup.aborted"
            self.say(self.T(key), error=True)
            if getattr(e, "reason", "") == "eof": self.say(self.T("setup.input_eof_how"), error=True)
            self.say_unchanged()
            return self.data
        except Exception as e:
            self.data["ok"] = False
            self.data["failed_step"] = self.data.get("failed_step") or "unknown"
            self.say(self.T("setup.unexpected_error", why=su.plain_error(e)), error=True)
            self.say(self.T("setup.unexpected_error_how"), error=True)
            return self.data
        finally:
            if old_hup is not su.MISSING:
                try: su.signal.signal(su.signal.SIGHUP, old_hup)
                except (ValueError, OSError): pass
            self.close()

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

__all__ = ['WizardStepsMixin']
