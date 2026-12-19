"""答案与交互：答案 JSON 读取与形状校验、交互问答、错误类型、脱敏和文案辅助。

Input:  scripts/setup.py 注入的 su（门面上的全局名字：i18n、MISSING、Wizard 等），用到时现取
Output: 下面的函数、AnswerBook/StepFailure/StepAbort 与 WizardAnswersMixin（问答相关方法）；setup.py 按 __all__ 绑回
Pos:    scripts/setup.py 拆出来的答案/交互部件；只放代码不放状态，全局名字都写成 su.X，测试 patch 门面即穿透
"""

def tr(lang, key, **kw):
    return su.i18n.tr(lang, key, **kw)

def tr_pair(key, **kw):
    """语言还没问出来之前的错误：一次取中英两种语言。"""
    return su.tr("zh", key, **kw), su.tr("en", key, **kw)

class StepFailure(Exception):
    def __init__(self, why, how=""):
        super().__init__(why)
        self.why, self.how = why, how

class StepAbort(Exception):
    def __init__(self, reason="user"):
        super().__init__(reason)
        self.reason = reason

class AnswerBook:
    """非交互答案。值是列表时，每次取下一项：同一步失败后可只重试这一步。
    add_dirs、search_roots 例外：列表就是答案本身（跟 config.json 同形），不当重试候选。"""
    FIELD_ALIASES = {
        "language": ("language", "lang", "语言"),
        "agent": ("agent", "controller", "main_agent", "master", "主控", "主控智能体"),
        "model": ("model", "agent_model", "模型"),
        "im": ("im", "channel", "channel_type", "IM", "渠道"),
        "instance_dir": ("instance_dir", "instance", "dir", "path", "target", "实例目录"),
        "workdir": ("workdir", "work_dir", "工作目录"),
        "add_dirs": ("add_dirs", "extra_dirs", "额外目录"),
        "search_roots": ("search_roots", "search_root", "知识库目录"),
        "name": ("name", "bot_name", "机器人名字"),
        "owner_name": ("owner_name", "owner", "主人名字"),
        "owner_open_id": ("owner_open_id", "owner_id", "主人open_id"),
        "bot_open_id": ("bot_open_id", "bot_id_open", "机器人open_id"),
        "owner_userid": ("owner_userid", "wecom_owner", "主人userid"),
        "app_id": ("app_id", "appId", "appid", "feishu_app_id"),
        "api_base": ("api_base",),
        "app_secret": ("app_secret", "appSecret", "secret", "feishu_app_secret"),
        "bot_id": ("bot_id", "wecom_bot_id"),
        "bot_secret": ("bot_secret", "wecom_secret", "wecom_bot_secret", "secret"),
    }
    CONFIG_LIST_FIELDS = {"add_dirs", "search_roots"}

    @classmethod
    def field_for(cls, key):
        norm = cls.norm(key)
        for field, names in cls.FIELD_ALIASES.items():
            if norm in {cls.norm(x) for x in names}: return field
        return ""

    def __init__(self, raw):
        self.raw = su.copy.deepcopy(raw) if isinstance(raw, dict) else {}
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

    @staticmethod
    def is_answer(val):
        """答案只收字符串或列表。普通键的列表是重试候选；add_dirs、search_roots 的列表是配置值本身。字典是答案对象，不是答案，读的时候跳过它去找。"""
        return isinstance(val, (str, list))

    @classmethod
    def blank_config_answer(cls, field, val):
        """add_dirs/search_roots 的空串或纯空白不算答案：老实例重跑时不能因此清空现值。"""
        return field in cls.CONFIG_LIST_FIELDS and isinstance(val, str) and not val.strip()

    def get(self, field, step, default=su.MISSING, channel=""):
        names = {self.norm(x) for x in self.aliases(field)}
        for box in self.containers(step, channel):
            for key, val in box.items():
                if self.norm(key) not in names or not self.is_answer(val): continue
                if self.blank_config_answer(field, val): continue
                if isinstance(val, list) and field not in self.CONFIG_LIST_FIELDS:
                    if not val: continue
                    self.used_lists.add((step, field))
                    return val.pop(0)
                return val
        return default

    def can_retry(self, step):
        """答案里还有留给这一步的下一份候选值。配置形状的列表是答案本身，不是候选值。"""
        channel = str(self.raw.get("im") or self.raw.get("channel") or "")
        for box in self.containers(step, channel):
            for key, val in box.items():
                if isinstance(val, list) and val and self.field_for(key) not in self.CONFIG_LIST_FIELDS: return True
        return False

    def peek(self, field, step, channel=""):
        """看一个答案但不消耗；用于跨步缺省（比如按 instance_dir 预读旧配置）。"""
        names = {self.norm(x) for x in self.aliases(field)}
        for box in self.containers(step, channel):
            for key, val in box.items():
                if self.norm(key) not in names or not self.is_answer(val): continue
                if self.blank_config_answer(field, val): continue
                if isinstance(val, list) and field not in self.CONFIG_LIST_FIELDS:
                    if val: return val[0]
                    continue
                return val
        return None

def load_answers(text):
    try:
        if su.os.path.exists(su.os.path.expanduser(text)):
            with open(su.os.path.expanduser(text), encoding="utf-8") as f: text = f.read()
    except (OSError, TypeError):
        pass
    return su.parse_answers(text)

def json_kind(value):
    """一份 JSON 值叫什么；报错时点名拿到的是什么。"""
    if value is None: return "null"
    if isinstance(value, bool): return "a boolean"
    if isinstance(value, (int, float)): return "a number"
    if isinstance(value, str): return "a string"
    if isinstance(value, list): return "an array"
    return "an object"

def parse_answers(text):
    """答案文本（文件内容、行内 JSON、stdin）只能是一个 JSON 对象。"""
    try:
        data = su.json.loads(text)
    except (ValueError, TypeError) as e:
        raise ValueError("answers JSON is invalid: " + str(e)) from e
    if not isinstance(data, dict): raise ValueError("answers JSON must be an object, not " + su.json_kind(data))
    return data

def answer_shape():
    """答案的形状表：向导认得的键，和每个键下面只收什么。

    text：   字符串答案，或留给同一步重试的字符串列表。
    dirs：   add_dirs 的答案：一个字符串，或与 config.json 同形的字符串列表。
    roots：  search_roots 的答案：一个字符串，或与 config.json 的 private.search_roots 同形的对象列表。
    answer： 只收一个字符串（im、instance 的列表分不清是重试答案还是别的，不收）。
    box：    答案对象：字典，且里面至少有一个表里的键。
    table：  步骤表：字典，里面每一步的值都是答案对象。
    im、instance、language、controller 既是答案键又是容器键：给字符串是答案，给字典是答案对象。
    """
    shape = {}
    def put(names, kinds):
        for name in names: shape[su.AnswerBook.norm(name)] = kinds
    for names in su.AnswerBook.FIELD_ALIASES.values(): put(names, ("text",))
    put(su.AnswerBook.FIELD_ALIASES["add_dirs"], ("dirs",))
    put(su.AnswerBook.FIELD_ALIASES["search_roots"], ("roots",))
    put(("instance", "im"), ("answer", "box"))
    put(("language", "controller"), ("text", "box"))
    put(("credentials", "feishu", "wecom") + tuple(s for s in su.Wizard.STEPS if s not in ("language", "controller", "im")), ("box",))
    put(("steps",), ("table",))
    return shape

def answer_type_errors(raw):
    """--answers 的形状按形状表（answer_shape）逐键核对，不按“像不像答案容器”猜。

    答案键下面再套字典一律算类型错并点名这个键，不往字典里看：里面的键向导也认得也不行
    （instance={"instance_dir": {"instance_dir": "x"}} 曾建出一个名字就叫 {'instance_dir': 'x'} 的实例）。
    容器键下面只收答案对象；整个答案不是 JSON 对象的也算类型错。表里没有的键向导不读，不管。
    返回 (字段, 键, 错在哪)：string 是类型错，object 是形状错，step_object 是步骤表下面不是答案对象，root 是整个答案不是对象。
    """
    if not isinstance(raw, dict): return [("answers", "answers", "root")]
    shape, bad = su.answer_shape(), []
    fields = {su.AnswerBook.norm(n): f for f, names in su.AnswerBook.FIELD_ALIASES.items() for n in names}

    def is_box(obj):
        return isinstance(obj, dict) and any(su.AnswerBook.norm(k) in shape for k in obj)

    def is_text(val):
        return isinstance(val, str) or (isinstance(val, list) and all(isinstance(x, str) for x in val))

    def is_dirs(val):
        return is_text(val)

    def is_roots(val):
        if isinstance(val, str): return True
        if not isinstance(val, list): return False
        for item in val:
            if not isinstance(item, dict): return False
            root = item.get("root")
            if not isinstance(root, str) or not root.strip(): return False
            exclude = item.get("exclude", [])
            if not isinstance(exclude, list) or not all(isinstance(x, str) for x in exclude): return False
        return True

    def walk(box):
        for key, val in box.items():
            norm = su.AnswerBook.norm(key)
            kinds = shape.get(norm)
            if not kinds: continue
            if "table" in kinds:
                if not isinstance(val, dict): bad.append((str(key), str(key), "object")); continue
                for name, sub in val.items():
                    if isinstance(sub, dict): walk(sub)
                    else: bad.append((str(name), str(name), "step_object"))
            elif isinstance(val, dict):
                if "box" not in kinds: bad.append((fields.get(norm, str(key)), str(key), "string"))
                elif is_box(val): walk(val)
                else: bad.append((str(key), str(key), "object"))
            elif not (("text" in kinds and is_text(val)) or ("dirs" in kinds and is_dirs(val)) or ("roots" in kinds and is_roots(val))
                      or ("answer" in kinds and isinstance(val, str))):
                if fields.get(norm): bad.append((fields[norm], str(key), "string"))
                else: bad.append((str(key), str(key), "object"))
    walk(raw)
    return bad

def answers_have_secret(raw):
    names = {su.AnswerBook.norm(x) for f in ("app_secret", "bot_secret") for x in su.AnswerBook.FIELD_ALIASES[f]}
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if su.AnswerBook.norm(k) in names and (isinstance(v, str) and v or isinstance(v, list) and any(isinstance(y, str) and y for y in v)): return True
                if walk(v): return True
        elif isinstance(x, list): return any(walk(v) for v in x)
        return False
    return walk(raw)

def secret_forms(sec):
    """一串 secret 在输出里可能带着转义出现：原样；JSON 转义（非 ASCII 留着，或写成 \\uXXXX）；正则转义（外部程序把它拼进正则或报错里）。"""
    return {sec, su.json.dumps(sec, ensure_ascii=False)[1:-1], su.json.dumps(sec)[1:-1], su.re.escape(sec)}

def plain_error(e):
    """安装向导给人看的意外错误：保留系统说明，不写异常类名。"""
    return str(e) or "unknown error"

def redact(text, secrets):
    """长的写法先遮：两串 secret 互为子串、或同一个 secret 的几种写法互为子串时，先遮短的会剩下一条尾巴。"""
    out = str(text or "")
    forms = set()
    for sec in secrets:
        if str(sec or ""): forms |= su.secret_forms(str(sec))
    for sec in sorted(forms, key=len, reverse=True):
        if len(sec) >= 8: out = out.replace(sec, "******")   # 太短的口令（测试夹具的 1 个字符那种）不打码：会把正常单词打烂
    return out

def redact_obj(obj, secrets):
    if isinstance(obj, str): return su.redact(obj, secrets)
    if isinstance(obj, list): return [su.redact_obj(x, secrets) for x in obj]
    if isinstance(obj, tuple): return tuple(su.redact_obj(x, secrets) for x in obj)
    if isinstance(obj, dict): return {k: su.redact_obj(v, secrets) for k, v in obj.items()}
    return obj

def json_diff(old, new):
    """两个 JSON 对象的递归差异；old 里没有或不同的键才进结果。向导只把这个结果交给 fsio.patch_json。"""
    if isinstance(old, dict) and isinstance(new, dict):
        out = {}
        for k, v in new.items():
            if k not in old: out[k] = su.copy.deepcopy(v)
            else:
                sub = su.json_diff(old[k], v)
                if sub is not su.MISSING: out[k] = sub
        return out or su.MISSING
    return su.copy.deepcopy(new) if new != old else su.MISSING

class WizardAnswersMixin:
    """answers 部件的方法；全局名字经 su 现取 scripts/setup.py 门面。"""

    def __init__(self, answers=None, interactive=True, input_func=None, secret_func=None, out=None, err=None,
                 env=None, im_validator=None, scaffold_runner=None, dep_which=None, command_runner=None):
        bad_types = su.answer_type_errors(answers or {})
        if bad_types:
            field, key, kind = bad_types[0]
            if kind == "root":
                raise ValueError(f"answers must be a JSON object / 答案必须是一个 JSON 对象（见 docs/quickstart.md）")
            if kind == "step_object":
                raise ValueError(f'answers key "{key}" under steps must be an object with keys the wizard knows / '
                                 f'steps 下的答案键 {key} 要是答案对象（见 docs/quickstart.md）')
            if kind == "object":
                raise ValueError(f'answers key "{key}" has the wrong shape: give a string or an object with keys the wizard knows / '
                                 f'答案键 {key} 的形状不对：要是字符串答案，或是键为向导认得的名字的答案对象（见 docs/quickstart.md）')
            expect_key = "setup.answer_expect." + (field if field in su.AnswerBook.CONFIG_LIST_FIELDS else "string")
            expect_zh, expect_en = su.tr_pair(expect_key)
            wrong_zh = su.tr("zh", "setup.answer_shape", name=key, field=field, expect=expect_zh)
            wrong_en = su.tr("en", "setup.answer_shape", name=key, field=field, expect=expect_en)
            raise ValueError(wrong_zh + " / " + wrong_en)
        self.answers = su.AnswerBook(answers or {})
        self.interactive = bool(interactive)
        self.input = input_func or input
        self.secret_input = secret_func or su.getpass.getpass
        self.out = out or su.sys.stdout
        self.err = err or su.sys.stderr
        self.env = dict(su.os.environ if env is None else env)
        self.im_validator = im_validator
        self.im_checker_error = ""
        if self.im_validator is None:
            try: self.im_validator = su.load_im_checker(self.env.get("YB_SETUP_IM_CHECK"))
            except Exception as e: self.im_checker_error = su.plain_error(e)
        self.scaffold_runner = scaffold_runner
        self.dep_which = dep_which
        self.command_runner = command_runner
        loc = str(self.answers.peek("language", "language") or self.env.get("LC_ALL") or self.env.get("LC_MESSAGES") or self.env.get("LANG") or su.locale.getlocale()[0] or "").lower()
        self.lang = "en" if loc.startswith("en") else "zh"
        self.secrets = []
        # --answers 文件/stdin 一进来，里面的 secret 就已经是“已知秘密”：校验器报错哪怕把另一次重试的值也带出来，也要整串遮住。
        secret_names = {su.AnswerBook.norm(x) for f in ("app_secret", "bot_secret") for x in su.AnswerBook.FIELD_ALIASES[f]}
        def collect_secrets(box):
            if isinstance(box, dict):
                for k, v in box.items():
                    secret_key = su.AnswerBook.norm(k) in secret_names
                    if secret_key and isinstance(v, str) and v: self.secrets.append(v)
                    elif secret_key and isinstance(v, list): self.secrets.extend(x for x in v if isinstance(x, str) and x)
                    elif isinstance(v, (dict, list)): collect_secrets(v)
            elif isinstance(box, list):
                for v in box: collect_secrets(v)
        collect_secrets(answers or {})
        self._wecom_secret = ""
        self._feishu_secret = ""
        self.answer_explicit = {}
        self.data = {"steps": {}}
        self.stage, self.outside, self.rollback_left = "", [], []    # 暂存目录、实例外的待换入文件、没还原回去的说明
        self.inst_lock, self.inst_dir, self.inst_made = None, "", False   # 实例目录本身的锁（和 scaffold 同一把）
        self.tmp = su.tempfile.TemporaryDirectory(prefix="yonty-setup-")

    def close(self):
        self.tmp.cleanup()
        self.close_lock()

    def say(self, text="", error=False):
        print(su.redact(text, self.secrets), file=(self.err if error else self.out), flush=True)

    def T(self, key, **kw):
        return su.tr(self.lang, key, **kw)

    def readline(self, prompt, secret=False):
        """问一句（secret 走不回显的输入）。输入在这里结束（Ctrl-D、stdin 到头）一律按中止处理，不当成意外错误。"""
        try: return (self.secret_input if secret else self.input)(prompt)
        except EOFError: raise su.StepAbort("eof") from None

    def ask(self, field, step, prompt_key, default="", secret=False, choices=(), channel="", required=True, shown_default=su.MISSING, **fmt):
        prompt = self.T(prompt_key, default=(default if shown_default is su.MISSING else shown_default), **fmt)
        explicit = False
        if self.interactive:
            while True:
                raw = self.readline(prompt + " ", secret)
                explicit = bool(str(raw).strip())
                val = str(default) if not str(raw).strip() and default not in (None, su.MISSING) else raw
                val = str(val).strip()
                if not val and not required:
                    self.answer_explicit[(step, field)] = explicit
                    return ""
                if val and (not choices or val.lower() in choices):
                    self.answer_explicit[(step, field)] = explicit
                    return val
                self.say(self.T("setup.bad_choice", choices="/".join(choices) if choices else " "), error=True)
        val = self.answers.get(field, step, su.MISSING, channel)
        if val is su.MISSING:
            if default not in (None, su.MISSING) and default != "":
                self.answer_explicit[(step, field)] = False
                return str(default)
            raise su.StepFailure(self.T("setup.answer_missing", field=field), self.T("setup.answer_missing_how", field=field))
        explicit = True
        val = str(val).strip()
        if not val and required: raise su.StepFailure(self.T("setup.value_required", field=field), self.T("setup.answer_missing_how", field=field))
        if choices and val.lower() not in choices:
            raise su.StepFailure(self.T("setup.bad_choice", choices="/".join(choices)), self.T("setup.answer_bad_how", field=field))
        self.answer_explicit[(step, field)] = explicit
        return val

    def was_explicit(self, step, field):
        return bool(self.answer_explicit.get((step, field)))

    def confirm_continue(self, step):
        if not self.interactive: return
        while True:
            val = str(self.readline(self.T("setup.retry_prompt") + " ")).strip().lower()
            choice = su.i18n.canon("setup_choice", val)
            if not val or choice == "retry": return
            if choice == "abort": raise su.StepAbort()
            self.say(self.T("setup.bad_choice", choices="Enter/q"), error=True)

    def locale_lang(self):
        """还没问到语言时先按哪种语言显示：--answers 里写了就按它，没写按系统语言（英文系统的人第一行就不该是中文）。"""
        if str(self.answers.peek("language", "language") or "").lower() in ("zh", "en"): return str(self.answers.peek("language", "language")).lower()
        loc = str(self.env.get("LC_ALL") or self.env.get("LC_MESSAGES") or self.env.get("LANG") or "").lower()
        return "en" if loc.startswith("en") else "zh"

    def step_language(self):
        loc = str(self.answers.peek("language", "language") or "")
        probe = self.read_existing_config(self.probable_instance_dir())
        if not loc and probe.get("language") in ("zh", "en"):
            default = probe["language"]
        else:
            if not loc:
                loc = str(self.env.get("LC_ALL") or self.env.get("LC_MESSAGES") or self.env.get("LANG") or su.locale.getlocale()[0] or "").lower()
            default = "en" if loc.startswith("en") else "zh"
        self.lang = default   # 这一步没答对时，报错也按缺省语言（英文系统的人看英文）
        lang = self.ask("language", "language", "setup.language_prompt", default=default, choices=("zh", "en"))
        self.lang = lang.lower()
        probs = [p for p in su.sysreq.problems(which=lambda c: self.which(c), run=lambda argv: self.run_cmd(argv)) if p.get("kind") in ("python_old", "no_tzdata")]
        if probs: raise su.StepFailure(su.sysreq.sentence(self.lang, probs))
        self.data["language"] = self.lang
        self.data["steps"]["language"] = "done"

__all__ = ['tr', 'tr_pair', 'StepFailure', 'StepAbort', 'AnswerBook', 'load_answers', 'json_kind', 'parse_answers', 'answer_shape', 'answer_type_errors', 'answers_have_secret', 'secret_forms', 'plain_error', 'redact', 'redact_obj', 'json_diff', 'WizardAnswersMixin']
