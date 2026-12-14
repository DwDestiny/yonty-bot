#!/usr/bin/env python3
"""命令行上手向导：交互模式和 --answers 非交互模式走同一套步骤。

Input:  答案 JSON、终端输入、PATH 里的智能体和 IM 命令行；测试可注入 im_validator、scaffold_runner、dep_which
Output: 实例目录里的 config.json、凭据文件（0600，经 app/fsio.py）、scaffold 生成的实例、state/runtime.json 的主控选择；
        飞书的应用配置在实例自己的 lark-cli 目录里（state/lark-cli/，起 lark-cli 时用 LARKSUITE_CLI_CONFIG_DIR、LARKSUITE_CLI_DATA_DIR 指过去，lark-cli 自己写、
        换入之后才写），用户级的 ~/.lark-cli 不读不写；IM 校验是注入的（im_validator、YB_SETUP_IM_CHECK、validate_im 替身）时向导不起 lark-cli；
        这些都先生成到实例旁的暂存目录（0700，凭据不进去），全部成功再逐个换进实例：先在实例里写换入日志，current 留到最后才原子地切，
        中途失败或被杀都按日志只用 rename 还原；服务每次启动前也按它回滚（scripts/recover_install.py）；
        已有实例在换入之前一个字节不动。装完后再清旧 release（Wizard.clean_releases）：scaffold 建成的只留最近 5 个，current 指着的和这次之前它指的那个不删，删不掉不影响生成、只在输出里说一句。
        向导不处理软链接：除了 scaffold 自己建的（current、指向 current/… 的代码和钩子），实例里有别的软链接就在开工前拒掉；
        state/ 里向导不碰的条目和 _tmp、node_modules、chat-ws 里面的不查（见 Wizard.link_check）。
        凭据路径（企微等，实例里、实例外都算）必须是绝对路径、任何一段都不是 . 或 ..，预检和写入用同一个路径字面：带 . 或 .. 的开工前就拒，让主人改 config.json。
        向导和 scaffold 锁实例目录本身，拿不到就是另一个安装/升级正在跑
Pos:    scripts/ 下的安装入口；发现复用 app/agents.py，体检复用 app/upgrade.py 的 missing_deps

用法:   python3 scripts/setup.py [--answers answers.json]
        --answers 也可以直接给一段不含 secret 的 JSON；带 secret 只收文件或 stdin。答案键见 docs/quickstart.md；嵌套在 steps、im、credentials、instance 下的同名键也认。
"""
import copy
import fcntl
import getpass
import importlib.util
import json
import locale
import os
import re
import shutil
import shlex
import signal
import stat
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
sysreq = load_app("sysreq")
journal = load_app("setupjournal")
wfpath = load_app("wfpath")   # 逐级 dir_fd 写入助手：向导直接写进实例的文件（凭据）和换入时的 rename 都从这里走，父目录任何一级是软链、现有文件有硬链接都拒


def tr(lang, key, **kw):
    return i18n.tr(lang, key, **kw)


def tr_pair(key, **kw):
    """语言还没问出来之前的错误：一次取中英两种语言。"""
    return tr("zh", key, **kw), tr("en", key, **kw)


# 测试注入点：monkeypatch 这个全局函数即可把真实飞书/企微换成本地假 IM。
# 形状：validate_im(channel, credentials, context) -> bool | (ok, message) | {"ok": bool, "message": str, "data": dict}
validate_im = None


_SCAFFOLD_LINKS = None


def scaffold_links():
    """scaffold 会在实例顶层建成的软链的名字，读 scripts/scaffold_manifest.py 这一份共享清单，不靠语法树猜 scaffold 的写法。
    清单取不到就抛错（宁可不跑，也不按一份猜的清单放行软链）。"""
    global _SCAFFOLD_LINKS
    if _SCAFFOLD_LINKS is None:
        path = os.path.join(ROOT, "scripts", "scaffold_manifest.py")
        spec = importlib.util.spec_from_file_location("yb_setup_scaffold_manifest", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _SCAFFOLD_LINKS = tuple(mod.INSTANCE_LINKS)
    return _SCAFFOLD_LINKS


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

    @staticmethod
    def is_answer(val):
        """答案只收字符串或列表。普通键的列表是重试候选；add_dirs、search_roots 的列表是配置值本身。字典是答案对象，不是答案，读的时候跳过它去找。"""
        return isinstance(val, (str, list))

    @classmethod
    def blank_config_answer(cls, field, val):
        """add_dirs/search_roots 的空串或纯空白不算答案：老实例重跑时不能因此清空现值。"""
        return field in cls.CONFIG_LIST_FIELDS and isinstance(val, str) and not val.strip()

    def get(self, field, step, default=MISSING, channel=""):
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
        if os.path.exists(os.path.expanduser(text)):
            with open(os.path.expanduser(text), encoding="utf-8") as f: text = f.read()
    except (OSError, TypeError):
        pass
    return parse_answers(text)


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
        data = json.loads(text)
    except (ValueError, TypeError) as e:
        raise ValueError("answers JSON is invalid: " + str(e)) from e
    if not isinstance(data, dict): raise ValueError("answers JSON must be an object, not " + json_kind(data))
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
        for name in names: shape[AnswerBook.norm(name)] = kinds
    for names in AnswerBook.FIELD_ALIASES.values(): put(names, ("text",))
    put(AnswerBook.FIELD_ALIASES["add_dirs"], ("dirs",))
    put(AnswerBook.FIELD_ALIASES["search_roots"], ("roots",))
    put(("instance", "im"), ("answer", "box"))
    put(("language", "controller"), ("text", "box"))
    put(("credentials", "feishu", "wecom") + tuple(s for s in Wizard.STEPS if s not in ("language", "controller", "im")), ("box",))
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
    shape, bad = answer_shape(), []
    fields = {AnswerBook.norm(n): f for f, names in AnswerBook.FIELD_ALIASES.items() for n in names}

    def is_box(obj):
        return isinstance(obj, dict) and any(AnswerBook.norm(k) in shape for k in obj)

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
            norm = AnswerBook.norm(key)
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
    names = {AnswerBook.norm(x) for f in ("app_secret", "bot_secret") for x in AnswerBook.FIELD_ALIASES[f]}
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if AnswerBook.norm(k) in names and (isinstance(v, str) and v or isinstance(v, list) and any(isinstance(y, str) and y for y in v)): return True
                if walk(v): return True
        elif isinstance(x, list): return any(walk(v) for v in x)
        return False
    return walk(raw)


def load_im_checker(spec):
    """从 YB_SETUP_IM_CHECK=<py 文件>:<函数名> 装进本地校验函数。只在向导进程里 import，不往源码检出写。"""
    text = str(spec or "").strip()
    if not text: return None
    path, sep, fname = text.rpartition(":")
    if not sep or not os.path.isabs(path) or not fname: raise ValueError("YB_SETUP_IM_CHECK must be /abs/file.py:function")
    unique = "_" + str(abs(hash((path, fname)))).replace("-", "")
    mod = importlib.util.spec_from_file_location("yb_setup_im_check" + unique, path)
    if not mod or not mod.loader: raise ValueError("YB_SETUP_IM_CHECK module cannot be loaded")
    m = importlib.util.module_from_spec(mod)
    mod.loader.exec_module(m)
    fn = getattr(m, fname, None)
    if not callable(fn): raise ValueError("YB_SETUP_IM_CHECK function not found: " + fname)
    return fn


def secret_forms(sec):
    """一串 secret 在输出里可能带着转义出现：原样；JSON 转义（非 ASCII 留着，或写成 \\uXXXX）；正则转义（外部程序把它拼进正则或报错里）。"""
    return {sec, json.dumps(sec, ensure_ascii=False)[1:-1], json.dumps(sec)[1:-1], re.escape(sec)}


def plain_error(e):
    """安装向导给人看的意外错误：保留系统说明，不写异常类名。"""
    return str(e) or "unknown error"


def redact(text, secrets):
    """长的写法先遮：两串 secret 互为子串、或同一个 secret 的几种写法互为子串时，先遮短的会剩下一条尾巴。"""
    out = str(text or "")
    forms = set()
    for sec in secrets:
        if str(sec or ""): forms |= secret_forms(str(sec))
    for sec in sorted(forms, key=len, reverse=True):
        if len(sec) >= 8: out = out.replace(sec, "******")   # 太短的口令（测试夹具的 1 个字符那种）不打码：会把正常单词打烂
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


def json_diff(old, new):
    """两个 JSON 对象的递归差异；old 里没有或不同的键才进结果。向导只把这个结果交给 fsio.patch_json。"""
    if isinstance(old, dict) and isinstance(new, dict):
        out = {}
        for k, v in new.items():
            if k not in old: out[k] = copy.deepcopy(v)
            else:
                sub = json_diff(old[k], v)
                if sub is not MISSING: out[k] = sub
        return out or MISSING
    return copy.deepcopy(new) if new != old else MISSING


class Wizard:
    def __init__(self, answers=None, interactive=True, input_func=None, secret_func=None, out=None, err=None,
                 env=None, im_validator=None, scaffold_runner=None, dep_which=None, command_runner=None):
        bad_types = answer_type_errors(answers or {})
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
            expect_key = "setup.answer_expect." + (field if field in AnswerBook.CONFIG_LIST_FIELDS else "string")
            expect_zh, expect_en = tr_pair(expect_key)
            wrong_zh = tr("zh", "setup.answer_shape", name=key, field=field, expect=expect_zh)
            wrong_en = tr("en", "setup.answer_shape", name=key, field=field, expect=expect_en)
            raise ValueError(wrong_zh + " / " + wrong_en)
        self.answers = AnswerBook(answers or {})
        self.interactive = bool(interactive)
        self.input = input_func or input
        self.secret_input = secret_func or getpass.getpass
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self.env = dict(os.environ if env is None else env)
        self.im_validator = im_validator
        self.im_checker_error = ""
        if self.im_validator is None:
            try: self.im_validator = load_im_checker(self.env.get("YB_SETUP_IM_CHECK"))
            except Exception as e: self.im_checker_error = plain_error(e)
        self.scaffold_runner = scaffold_runner
        self.dep_which = dep_which
        self.command_runner = command_runner
        loc = str(self.answers.peek("language", "language") or self.env.get("LC_ALL") or self.env.get("LC_MESSAGES") or self.env.get("LANG") or locale.getlocale()[0] or "").lower()
        self.lang = "en" if loc.startswith("en") else "zh"
        self.secrets = []
        # --answers 文件/stdin 一进来，里面的 secret 就已经是“已知秘密”：校验器报错哪怕把另一次重试的值也带出来，也要整串遮住。
        secret_names = {AnswerBook.norm(x) for f in ("app_secret", "bot_secret") for x in AnswerBook.FIELD_ALIASES[f]}
        def collect_secrets(box):
            if isinstance(box, dict):
                for k, v in box.items():
                    secret_key = AnswerBook.norm(k) in secret_names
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
        self.tmp = tempfile.TemporaryDirectory(prefix="yonty-setup-")

    def close(self):
        self.tmp.cleanup()
        self.close_lock()

    def say(self, text="", error=False):
        print(redact(text, self.secrets), file=(self.err if error else self.out), flush=True)

    def T(self, key, **kw):
        return tr(self.lang, key, **kw)

    def readline(self, prompt, secret=False):
        """问一句（secret 走不回显的输入）。输入在这里结束（Ctrl-D、stdin 到头）一律按中止处理，不当成意外错误。"""
        try: return (self.secret_input if secret else self.input)(prompt)
        except EOFError: raise StepAbort("eof") from None

    def ask(self, field, step, prompt_key, default="", secret=False, choices=(), channel="", required=True, shown_default=MISSING, **fmt):
        prompt = self.T(prompt_key, default=(default if shown_default is MISSING else shown_default), **fmt)
        explicit = False
        if self.interactive:
            while True:
                raw = self.readline(prompt + " ", secret)
                explicit = bool(str(raw).strip())
                val = str(default) if not str(raw).strip() and default not in (None, MISSING) else raw
                val = str(val).strip()
                if not val and not required:
                    self.answer_explicit[(step, field)] = explicit
                    return ""
                if val and (not choices or val.lower() in choices):
                    self.answer_explicit[(step, field)] = explicit
                    return val
                self.say(self.T("setup.bad_choice", choices="/".join(choices) if choices else " "), error=True)
        val = self.answers.get(field, step, MISSING, channel)
        if val is MISSING:
            if default not in (None, MISSING) and default != "":
                self.answer_explicit[(step, field)] = False
                return str(default)
            raise StepFailure(self.T("setup.answer_missing", field=field), self.T("setup.answer_missing_how", field=field))
        explicit = True
        val = str(val).strip()
        if not val and required: raise StepFailure(self.T("setup.value_required", field=field), self.T("setup.answer_missing_how", field=field))
        if choices and val.lower() not in choices:
            raise StepFailure(self.T("setup.bad_choice", choices="/".join(choices)), self.T("setup.answer_bad_how", field=field))
        self.answer_explicit[(step, field)] = explicit
        return val

    def was_explicit(self, step, field):
        return bool(self.answer_explicit.get((step, field)))

    def confirm_continue(self, step):
        if not self.interactive: return
        while True:
            val = str(self.readline(self.T("setup.retry_prompt") + " ")).strip().lower()
            choice = i18n.canon("setup_choice", val)
            if not val or choice == "retry": return
            if choice == "abort": raise StepAbort()
            self.say(self.T("setup.bad_choice", choices="Enter/q"), error=True)

    def run_cmd(self, argv, input_text=None, timeout=30, cwd=None, pass_fds=(), env=None):
        env = dict(self.env, **(env or {}))   # env 是在这一份上多给的变量（起 lark-cli 时带实例自己的配置目录）
        if self.command_runner: return self.command_runner(argv, input_text=input_text, timeout=timeout, env=env, cwd=cwd)
        try:
            kw = {"capture_output": True, "text": True, "timeout": timeout, "env": env, "cwd": cwd, "pass_fds": tuple(pass_fds)}
            if input_text is not None:
                return subprocess.run(argv, input=input_text, **kw)
            return subprocess.run(argv, stdin=subprocess.DEVNULL, **kw)
        except OSError as e:
            return subprocess.CompletedProcess(argv, 127, "", plain_error(e))
        except subprocess.TimeoutExpired as e:
            return subprocess.CompletedProcess(argv, 124, e.stdout or "", (e.stderr or "") + " timeout")

    def which(self, cmd):
        if callable(self.dep_which): return self.dep_which(cmd)
        if isinstance(self.dep_which, dict): return self.dep_which.get(cmd)
        return shutil.which(cmd, path=self.env.get("PATH"))

    def no_exec_on_path(self, name):
        """PATH 的绝对项里有这个名字的文件、只是没有执行权限：返回它的路径，没有返回空串。_exe 只认有执行位的，这样的一道“没装”，
        可文件明明在：向导要说“<程序> 起不来：没有执行权限”。只查文件在不在，不起它。"""
        if not name or os.sep in name: return ""
        for d in (self.env.get("PATH") or "").split(os.pathsep):
            if d and os.path.isabs(d):
                p = os.path.join(d, name)
                if os.path.isfile(p) and not os.access(p, os.X_OK): return p
        return ""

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
                    info = {"installed": False, "status": "unusable", "why": plain_error(e), "catalog": {}, "models": [], "program": ""}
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
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v
        return rows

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
                loc = str(self.env.get("LC_ALL") or self.env.get("LC_MESSAGES") or self.env.get("LANG") or locale.getlocale()[0] or "").lower()
            default = "en" if loc.startswith("en") else "zh"
        self.lang = default   # 这一步没答对时，报错也按缺省语言（英文系统的人看英文）
        lang = self.ask("language", "language", "setup.language_prompt", default=default, choices=("zh", "en"))
        self.lang = lang.lower()
        probs = [p for p in sysreq.problems(which=lambda c: self.which(c), run=lambda argv: self.run_cmd(argv)) if p.get("kind") in ("python_old", "no_tzdata")]
        if probs: raise StepFailure(sysreq.sentence(self.lang, probs))
        self.data["language"] = self.lang
        self.data["steps"]["language"] = "done"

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
            with open(os.path.join(APP, "deps.json"), encoding="utf-8") as f: rows = json.load(f)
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
            raise StepFailure(self.T("setup.no_usable_agent"), self.T("setup.no_usable_agent_how"))
        self.data["steps"]["agents"] = "done"

    def step_controller(self):
        rows = [r for r in self.data.get("agents") or [] if r.get("usable")]
        if not rows: raise StepFailure(self.T("setup.no_usable_agent"), self.T("setup.no_usable_agent_how"))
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
            raw = self.answers.get("agent", "controller", MISSING)
            if raw is MISSING or not str(raw).strip(): raw = default
            raw = norm(raw)
            if raw not in choices:
                raise StepFailure(self.T("setup.agent_cannot_use", agent=raw), self.T("setup.agent_cannot_use_how", choices=", ".join(choices)))
        row = next(r for r in rows if r["name"] == raw)
        model = ""
        models = row.get("models") or []
        model_explicit = False
        if models:
            free = [m for m in models if m.get("free") and not m.get("paid")]
            rec = (free or models)[0].get("id")
            got = self.answers.get("model", "controller", MISSING, raw) if not self.interactive else MISSING
            model_explicit = got is not MISSING and bool(str(got).strip())
            model = str(got if model_explicit else rec).strip()
            if model not in {m.get("id") for m in models}:
                raise StepFailure(self.T("setup.model_not_in_list", model=model), self.T("setup.model_not_in_list_how", agent=row["label"]))
            self.say(self.T("setup.agent_model_chosen", agent=row["label"], model=model))
        agent_explicit = bool(typed) if self.interactive else bool(self.answers.peek("agent", "controller"))
        self.data["controller"] = {"agent": raw, "model": model, "agent_explicit": agent_explicit, "model_explicit": model_explicit}
        self.data["steps"]["controller"] = "done"

    # ---------- 步骤 4：IM 凭据 ----------
    def json_cmd(self, argv, input_text=None, env=None):
        r = self.run_cmd(argv, input_text=input_text, env=env)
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

    def feishu_existing_app(self, inst):
        if self.im_injected(): return ""   # 校验是注入的：不碰 lark-cli
        obj, _ = self.json_cmd(["lark-cli", "config", "show"], env=self.lark_env(inst))
        return self.deep_find(obj, ("appId", "app_id"))

    LARK_ENV = ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")   # lark-cli 认的两个环境变量：配置目录、数据目录（应用密钥的加密文件和主密钥在数据目录里）

    def lark_dirs(self, inst):
        """实例自己的 lark-cli 配置目录、数据目录（都在实例 state/lark-cli/ 下）。实例带着它自己这一份，用户级的 ~/.lark-cli 不读、不写：
        用户本机的 lark-cli 可能正给别的应用用着。两个环境变量指过去后 lark-cli 把缺的目录自己建出来（0700）。"""
        d = os.path.join(inst, "state", "lark-cli")
        return os.path.join(d, "config"), os.path.join(d, "data")

    def lark_env(self, inst):
        return dict(zip(self.LARK_ENV, self.lark_dirs(inst)))

    def im_injected(self):
        """IM 校验是注入的（测试开关：im_validator 参数、YB_SETUP_IM_CHECK、validate_im 替身）：凭据由它验，向导不起 lark-cli、不触达真 IM 的接口。"""
        return callable(self.im_validator) or validate_im is not None

    def validate_feishu(self, creds, inst=""):
        fn = self.im_validator or validate_im
        if self.im_checker_error and not fn: return False, self.im_checker_error, {}
        if fn:
            try:
                return norm_validation(call_validator(fn, "feishu", creds, {"wizard": self}))
            except Exception as e:
                return False, redact(plain_error(e), self.secrets), {}
        if not creds.get("app_secret"):
            r = self.run_cmd(["lark-cli", "api", "GET", "/open-apis/bot/v3/info", "--as", "bot", "--jq", ".data.open_id"], timeout=30, env=self.lark_env(inst))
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
            return False, plain_error(e), {}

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
        have = os.path.exists(os.path.join(self.lark_dirs(inst)[0], "config.json"))
        if creds.get("app_secret") and not (creds.get("secret_reused") and have):
            argv = ["lark-cli", "config", "init", "--app-id", creds["app_id"], "--app-secret-stdin", "--brand", "feishu"]
            r = self.run_cmd(argv, input_text=creds["app_secret"] + "\n", timeout=30, env=self.lark_env(inst))
            if r.returncode:
                raise StepFailure(self.T("setup.im_config_failed", im="feishu"), redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip())
            try:
                cf = os.path.join(self.lark_dirs(inst)[0], "config.json")
                if os.path.exists(cf): os.chmod(cf, 0o600)
            except OSError as e:
                raise StepFailure(self.T("setup.im_config_failed", im="feishu"), self.T("setup.im_config_mode_how", why=plain_error(e))) from e
        return self.read_feishu_user(inst)

    def lark_login_command(self, inst):
        config_dir, data_dir = self.lark_dirs(inst)
        return f"LARKSUITE_CLI_CONFIG_DIR={config_dir} LARKSUITE_CLI_DATA_DIR={data_dir} lark-cli auth login"

    def note_lark_login(self, inst, hints):
        """实例有了自己的 lark-cli 配置、里面还没有主人的用户登录态：说清怎么在实例这一份里登一次（老实例迁移过来也要再登一次）。"""
        if hints.get("owner_open_id") or not os.path.exists(os.path.join(self.lark_dirs(inst)[0], "config.json")): return
        self.say(self.T("setup.user_login_missing"))
        self.say(self.T("setup.user_login_missing_how", command=self.lark_login_command(inst)))

    def validate_wecom(self, creds):
        fn = self.im_validator or validate_im
        if self.im_checker_error and not fn: return False, self.im_checker_error, {}
        if fn:
            try:
                return norm_validation(call_validator(fn, "wecom", creds, {"wizard": self}))
            except Exception as e:
                return False, redact(plain_error(e), self.secrets), {}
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
            payload = json.dumps({"bot_id": creds["bot_id"], "secret": creds["bot_secret"]}).encode()
            fd, other_end, secret_path = None, None, ""
            if hasattr(os, "memfd_create"):
                fd = os.memfd_create("yb-wecom-validate")
                os.write(fd, payload); os.lseek(fd, 0, os.SEEK_SET); os.fchmod(fd, 0o600)
                secret_path = f"/proc/self/fd/{fd}"
            else:   # 没有 memfd 的系统用管道：凭据只过内存，不落盘
                fd, other_end = os.pipe()
                os.write(other_end, payload); os.close(other_end); other_end = None
                secret_path = f"/dev/fd/{fd}"
            os.set_inheritable(fd, True)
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
            try: r = self.run_cmd([node, js, secret_path], timeout=20, cwd=cache, pass_fds=(fd,))
            finally:
                os.close(fd)
                if other_end is not None: os.close(other_end)
            line = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
            try: obj = json.loads(line)
            except ValueError: obj = {"ok": r.returncode == 0, "message": redact((r.stdout or "") + (r.stderr or ""), self.secrets).strip()}
            return bool(obj.get("ok")), redact(obj.get("message") or "", self.secrets), {}
        except Exception as e:
            return False, plain_error(e), {}

    def probable_instance_dir(self):
        raw = self.answers.peek("instance_dir", "generate")
        if raw: return os.path.abspath(self.expand(str(raw)))
        return os.path.abspath(os.path.join(os.path.expanduser(self.env.get("HOME", "~")), "work", "mybot"))

    def validate_instance_dir(self, inst):
        real_inst = os.path.realpath(inst)
        real_root = os.path.realpath(ROOT)
        if real_inst == real_root or real_inst.startswith(real_root.rstrip(os.sep) + os.sep):
            raise StepFailure(self.T("setup.instance_in_checkout", instance=inst), self.T("setup.instance_in_checkout_how"))
        if os.path.lexists(inst) and not os.path.isdir(inst):
            raise StepFailure(self.T("setup.instance_not_dir", instance=inst), self.T("setup.instance_not_dir_how"))

    def existing_channel(self, cfg):
        if not cfg: return ""
        ch = cfg.get("channels") or {}
        fs = bool((ch.get("feishu") or {}).get("enabled", True))
        wx = bool((ch.get("wecom") or {}).get("enabled", False))
        if fs: return "feishu"
        if wx: return "wecom"
        return ""

    def existing_controller(self, inst, cfg):
        runtime = self.read_json(os.path.join(inst, "state", "runtime.json"))
        catalog = self.read_json(os.path.join(inst, "state", "agents-models.json"))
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
        old_default = os.path.join(os.path.expanduser(self.env.get("HOME", "~")), "work", "mybot")
        inst = os.path.abspath(self.expand(self.ask("instance_dir", "generate", "setup.instance_prompt", default=old_default)))
        self.validate_instance_dir(inst)
        self.data["instance_dir"] = inst
        existing = self.read_existing_config(inst)
        self.data["existing_config"] = existing
        self.adopt_existing_defaults(inst, existing)
        return inst

    @staticmethod
    def read_json(path):
        try:
            with open(path, encoding="utf-8") as f: d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def credential_path(inst, channel, cfg=None):
        if channel == "wecom":
            path = str((((cfg or {}).get("channels") or {}).get("wecom") or {}).get("credentials") or "")
            if path and os.path.isabs(path): return path
            if path and path not in ("wecom-cli",): return os.path.join(inst, path)
            return os.path.join(inst, "state", "wecom-credentials.json")
        return os.path.join(inst, "state", "feishu-credentials.json")

    def existing_wecom_credentials(self, inst=None, cfg=None):
        """重跑时读本实例凭据作缺省。只读不清屏、不外传。"""
        inst = inst or self.data.get("instance_dir") or self.probable_instance_dir()
        cfg = self.read_existing_config(inst) if cfg is None else cfg
        path = os.path.abspath(self.expand(self.credential_path(inst, "wecom", cfg)))
        return self.read_json(path), path

    def existing_feishu_credentials(self, inst=None, cfg=None):
        inst = inst or self.data.get("instance_dir") or self.probable_instance_dir()
        cfg = self.read_existing_config(inst) if cfg is None else cfg
        path = os.path.abspath(self.expand(self.credential_path(inst, "feishu", cfg)))
        return self.read_json(path), path

    def show_failed_step(self, step, why, how=""):
        self.say(self.T("setup.step_failed", step=step, why=why), error=True)
        if how: self.say(self.T("setup.step_fix", how=how), error=True)

    def secret_value(self, field, step, prompt_key, channel, old_secret, ident, old_ident):
        """取一份 secret：交互式不回显；留空且仍是同一个应用/机器人时沿用旧值。返回 (secret, reused)。"""
        if self.interactive:
            secret = self.readline(self.T(prompt_key) + " ", secret=True)
        else:
            got = self.answers.get(field, step, MISSING, channel)
            secret = "" if got is MISSING else got
        secret = str(secret or "").strip()
        reused = bool(old_secret and secret == old_secret and str(ident) == str(old_ident))
        if not secret and old_secret and str(ident) == str(old_ident):
            secret, reused = str(old_secret), True
        return secret, reused

    def retry_im_or_raise(self, why, how):
        if self.interactive or self.answers.can_retry("im"):
            self.show_failed_step("im", why, how)
            return True
        raise StepFailure(why, how)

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
                msg, extra = redact(msg, self.secrets), redact_obj(extra, self.secrets)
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
                msg, extra = redact(msg, self.secrets), redact_obj(extra, self.secrets)
                if ok: break
                why = self.T("setup.im_invalid", im="wecom", why=msg or self.T("setup.no_detail"))
                if not self.retry_im_or_raise(why, self.T("setup.im_invalid_how", im="wecom")): raise AssertionError("unreachable")
            self.data["im"].update(credentials={"bot_id": bot_id, "secret_reused": reused}, validation=extra if isinstance(extra, dict) else {})
        self.say(self.T("setup.validated", im=im))
        self.data["steps"]["im"] = "done"

    # ---------- 步骤 5：生成实例 ----------
    def read_existing_config(self, inst):
        try:
            # 不带阻塞地打开：config.json 指到管道、设备上时读不到就当没有（普通 open 会一直等写入的一方，向导卡死在这里）
            fd = os.open(os.path.join(inst, "config.json"), os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            with os.fdopen(fd, encoding="utf-8") as f: d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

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
                row = copy.deepcopy(item)
                row["root"] = str(row.get("root") or "").strip()
                row["exclude"] = [str(x).strip() for x in row.get("exclude", []) if str(x).strip()]
                out.append(row)
            return out
        return [{"root": x.strip(), "exclude": []} for x in str(value).split(",") if x.strip()]

    def make_config(self, inst, vals):
        example = os.path.join(APP, "config.example.json")
        with open(example, encoding="utf-8") as f: base = json.load(f)
        old = self.read_existing_config(inst)
        cfg = copy.deepcopy(old or base)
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
        add_dirs = self.answers.get("add_dirs", "generate", MISSING)
        if add_dirs is not MISSING:
            cfg["add_dirs"] = self.path_list_answer(add_dirs)
        roots = self.answers.get("search_roots", "generate", MISSING)
        if roots is not MISSING:
            cfg.setdefault("private", {})["search_roots"] = self.search_roots_answer(roots)
        tasks = cfg.setdefault("tasks", {})
        tasks["default_agent"] = (self.data.get("controller") or {}).get("agent") or tasks.get("default_agent") or "claude"
        root = str(tasks.get("root") or "")
        if root in ("", "~/work/.bot-tasks"):
            tasks["root"] = os.path.join(vals["workdir"], ".bot-tasks")
        return cfg

    # ---------- 步骤 5：暂存、换入 ----------
    # 已有实例在全部答案确认之前一个字节都不动，确认之后也是：先生成到实例旁的暂存目录，全部成功再逐个换进去。
    STAGE_SKIP = ("logs", "node_modules", "inbox", "chat-ws", "_tmp")        # scaffold 不读、运行中还会变的目录：不拷进暂存
    STAGE_STATE = ("projects.json", "runtime.json", "cross_im_confirmed")    # state 里 scaffold 要读的几个文件

    def open_stage(self, inst):
        """暂存目录和实例同名（服务文件按目录名起名），放在实例旁边的一个临时目录里，备份也在那里；换入就是同一个文件系统里的一次 rename。
        实例的上级目录建不出临时目录（只读），或者实例自己是挂载点、和上级不在同一个文件系统时，退而放在实例里面。
        建不出来就停在这里，实例还没动。"""
        name = os.path.basename(inst.rstrip(os.sep)) or "inst"
        parent = os.path.dirname(inst)
        try:
            # 实例自己是挂载点（和上级目录不在同一个文件系统）时 rename 换不进去：暂存只能放在实例里面
            if os.path.isdir(inst) and os.stat(parent).st_dev != os.stat(inst).st_dev: raise OSError("instance is a mount point")
            os.makedirs(parent, exist_ok=True)
            holder = tempfile.mkdtemp(prefix=f".{name}.yb-setup-", dir=parent)
        except OSError:
            if not os.path.isdir(inst): raise
            holder = tempfile.mkdtemp(prefix=".yb-setup-", dir=inst)
        try:
            stage, backup = os.path.join(holder, name), os.path.join(holder, "backup")
            os.mkdir(stage, 0o700); os.mkdir(backup, 0o700)
        except BaseException:
            shutil.rmtree(holder, ignore_errors=True)
            raise
        self.stage = stage
        return holder

    # 预检不进去的目录：releases（current 指向的目录也在里面，scaffold 建的钩子链接不是向导的事；里面的条目按起名规则另核）、state（只查 STATE_FILES 和点名的凭据文件）、
    # 运行中会变、向导不抄也不写的 node_modules、_tmp、chat-ws。目录自己是软链的照样拒
    LINK_SKIP = ("releases", "state", "node_modules", "_tmp", "chat-ws")
    STATE_FILES = STAGE_STATE + ("agents-models.json",)   # state 里向导会抄进暂存（STAGE_STATE）或读写（runtime.json、agents-models.json）的；凭据文件另点名
    RELEASE_RE = re.compile(r"[0-9]{4,}-(?:[0-9a-f]{7,40}|v[0-9A-Za-z.+-]+)")   # scaffold 的 build_release 起的 release 名：<序号>-<提交>（取不到提交就是 v<版本>）
    SCAFFOLD_CURRENT = re.compile(r"releases/" + RELEASE_RE.pattern)   # current → releases/<序号>-<提交>
    SCAFFOLD_HALF_DONE = re.compile(r"\." + RELEASE_RE.pattern + r"\.[0-9]+")   # 没做完的 release：.<序号>-<提交>.<进程号>，scaffold 自己清

    def scaffold_link(self, name, p):
        """实例顶层的这一条软链是 scaffold 自己建的、而且正是它会建成的样子：current → releases/<序号>-<提交>，代码和钩子 → current/<同名>（scaffold_links()）。
        只有这种放行；copy_into 也不抄它，scaffold 在暂存里重建。"""
        if not os.path.islink(p): return False
        target = os.readlink(p)
        return target == os.path.join("current", name) if name in scaffold_links() else name == "current" and bool(self.SCAFFOLD_CURRENT.fullmatch(target))

    def link_check(self, inst, extra=()):
        """开工前（动任何文件之前）把实例里的软链接数一遍。向导不处理软链接：只放行 scaffold 自己建的（scaffold_link），别的一律拒——
        config.json、守则、prompts、roles、凭据，指向目录的、指向实例外的、目标不在的，连 scaffold 管的名字指向别处的（代码链到实例外、
        链到 current/ 下别的名字，守则或 config.json 链到 current/ 下）也一样。说清每个文件、它指向哪里、换成普通文件后重跑，实例一个字节没动。
        不进去的只有 LINK_SKIP 这几处（目录自己是软链的照样拒），其余整棵树逐层看；state 只查 STATE_FILES 和 extra 点名的凭据文件
        （向导会抄进暂存或读写的那几个），state/ 其余的条目和 _tmp、node_modules、chat-ws 里面的软链向导不碰，不管。
        releases/ 自己不进去，但里面的条目另核：名字得是 scaffold 起的（RELEASE_RE，没做完的半成品 SCAFFOLD_HALF_DONE）而且是目录，
        别的条目（多出来的文件、目录、.0009-attacker 这种）拒；每个 release 里再按 scaffold 的清单核链接（release_links）。
        extra 点名的文件（凭据）是向导直接写的：它要经过的每一级上级目录都不能是软链——实例里的从实例根往下看，实例外的（自定义的绝对路径）从 / 往下看
        （以前实例外的直接跳过，父目录是软链要到换入之后写凭据时才拒）；现有文件有硬链接也拒（改权限会连实例外那份一起改）。
        写入时 wfpath 的逐级助手再拒一遍，这里是为了开工前就说清、实例一个字节不动。
        extra 点名的凭据路径还得是绝对路径、任何一段都不是 . 或 ..：预检照写的字面逐级看，写入层先化简 ..，带 .. 的两边走的不是同一条路
        （第十四轮复现：missing/../credlink/x.json 预检在 missing 处停扫，漏了化简后的软链父目录，换入之后写凭据才拒，config、current 已经换了）。
        预检和写入用同一个路径字面，不各自化简；带 . 或 .. 的开工前就拒，改的是 config.json 里的那一段。"""
        bad, stray, faulty = [], [], []

        def check(p):
            if os.path.islink(p): bad.append(self.T("setup.link_line", path=p, target=os.readlink(p)))

        def path_faults(p):
            """凭据路径本身不合要求的各处：不是绝对路径、哪一段是 . 或 ..。一类说一行（.. 和 . 各算一类），照原样点名整条路径。"""
            parts = str(p).split(os.sep)
            return ([] if os.path.isabs(p) else [self.T("setup.path_relative_line", path=p)]) + [
                self.T("setup.path_dot_line", path=p, part=seg) for seg in ("..", ".") if seg in parts]

        def parent_links(p):
            """p 要经过的上级目录里，哪些是软链：实例里的从实例根往下看，实例外的（自定义到实例外的绝对凭据路径）从 / 往下看。
            不先化简 ..：软链后面的 .. 物理上落到它指向的那个目录的上一级，照化简后的路径看就漏了这级软链，所以照写的顺序逐级看。"""
            p, root = (os.path.abspath(p) if not os.path.isabs(p) else p), inst.rstrip(os.sep) or os.sep
            d, out = os.path.dirname(p), []
            q = root if d == root or d.startswith(root + os.sep) else os.sep
            for part in d[len(q):].split(os.sep):
                if part in ("", "."): continue
                if part == "..": q = os.path.dirname(q); continue
                q = os.path.join(q, part)
                if os.path.islink(q): out.append(q)
                elif not os.path.isdir(q): break
            return out

        def walk(d, top=False):
            for name in sorted(os.listdir(d)):
                s = os.path.join(d, name)
                if top and self.scaffold_link(name, s): continue
                if os.path.islink(s): check(s)
                elif top and name in self.LINK_SKIP: continue
                elif os.path.isdir(s): walk(s)
        walk(inst, top=True)
        for name in self.STATE_FILES: check(os.path.join(inst, "state", name))
        rel_dir = os.path.join(inst, "releases")
        if os.path.isdir(rel_dir) and not os.path.islink(rel_dir):
            for name in sorted(os.listdir(rel_dir)):
                r = os.path.join(rel_dir, name)
                if os.path.islink(r): check(r)      # release 条目自己是软链
                elif not (self.SCAFFOLD_HALF_DONE.fullmatch(name) or self.RELEASE_RE.fullmatch(name)) or not os.path.isdir(r):
                    stray.append(r)   # 不是 scaffold 起的名字，或者名字像 release 却不是目录
                else:
                    for p, t in sorted(self.release_links(r).items()): check(p)
        for p in extra:
            check(p)
            # 带 .. 或 . 的照旧把软链、硬链接也查一遍、逐条点名：改掉那一段之后还剩什么，一次说全。软链后面的 .. 物理上落到它指向的目录的上一级，
            # 这里点的就是那一级（parent_links 照写的顺序看）；写入层化简后走的是另一条路，所以这类路径下面一并拒，不让两边各看各的
            faulty += path_faults(p)
            for q in parent_links(p): bad.append(self.T("setup.link_parents_line", path=q, target=os.readlink(q), file=p))
            try: nlink = os.stat(p, follow_symlinks=False).st_nlink
            except OSError: nlink = 1
            if nlink > 1: bad.append(self.T("setup.hard_line", path=p, nlink=nlink))
        if bad or stray or faulty:
            why = "\n".join(x for x in (self.T("setup.link_rejected", lines="\n".join(bad)) if bad else "",
                                        self.T("setup.release_rejected", lines="\n".join(self.T("setup.release_line", path=p) for p in stray)) if stray else "",
                                        self.T("setup.path_rejected", lines="\n".join(faulty)) if faulty else "") if x)
            how = "\n".join(x for x in (self.T("setup.link_how") if bad else "", self.T("setup.release_how") if stray else "",
                                        self.T("setup.path_how") if faulty else "") if x)
            raise StepFailure(why, how)

    HOOK_LINKS = {"hooks/git": ("fcb-forward", "fcb-githook"), "hooks/git-owner": ("../git/fcb-forward", "../git/fcb-githook")}   # 和 scripts/scaffold.py 的 build_release 同一份形状

    def release_links(self, release):
        """一个 release 里不是 scaffold 建成样子的软链：路径 → 指向。scaffold 只在 hooks/git、hooks/git-owner 里建链接，指向本 release 里的
        fcb-forward（pre-push 是 fcb-githook）；别处出现的、指向别的（改指实例外、指到别的 release、bridge.py 被换成链接）都算。"""
        bad = {}
        for d, dirs, files in os.walk(release, followlinks=False):
            for name in dirs + files:
                p = os.path.join(d, name)
                if os.path.islink(p) and os.readlink(p) not in self.HOOK_LINKS.get(os.path.relpath(os.path.dirname(p), release), ()):
                    bad[p] = os.readlink(p)
        return bad

    def copy_into(self, src, dst, holder, top=False):
        """把现有实例拷一份进暂存目录，scaffold 在这份上生成：普通文件连权限和时间一起拷。
        软链只剩两种（link_check 开工前把别的都拒光了）：顶层的 current 和指向 current/… 的代码、钩子不抄，scaffold 在暂存里重建；
        releases/ 里 scaffold 建的钩子链接照原样链过去、不跟着走（老 release 原样留着，换入时比得出“一样”、不换）。"""
        if not os.path.isdir(src): return
        os.makedirs(dst, exist_ok=True)
        for name in sorted(os.listdir(src)):
            s, d = os.path.join(src, name), os.path.join(dst, name)
            if s == holder or (top and (name in self.STAGE_SKIP or name == "state")): continue
            if top and self.scaffold_link(name, s): continue
            if os.path.islink(s): shutil.copy2(s, d, follow_symlinks=False)
            elif os.path.isdir(s): self.copy_into(s, d, holder)
            elif os.path.isfile(s): shutil.copy2(s, d)
        if top and os.path.isdir(os.path.join(src, "state")):
            for name in self.STAGE_STATE:
                s = os.path.join(src, "state", name)
                if os.path.isfile(s):
                    os.makedirs(os.path.join(dst, "state"), exist_ok=True)
                    shutil.copy2(s, os.path.join(dst, "state", name))

    @staticmethod
    def assert_no_links(stage):
        """暂存里除了 releases/（scaffold 自己建的钩子链接，照原样链过来的）不许有任何软链：link_check 开工前把别的都拒光了，这里再核一遍
        （预检和抄之间有人放进一条也过不了）。有就是内部错误，关掉（实例还没动）。scaffold 跑完之后暂存里的是它自己建的，不再查。"""
        for d, dirs, files in os.walk(stage, followlinks=False):
            if d == stage: dirs[:] = [x for x in dirs if x != "releases"]
            for name in dirs + files:
                p = os.path.join(d, name)
                if os.path.islink(p): raise RuntimeError(f"symlink in the stage: {p}")

    def staged_path(self, final, inst):
        """一个最终路径在暂存目录里的对应物。实例目录里的按相对位置放，换入时按目录树逐个对；
        实例外的（自定义的凭据路径）放进临时目录的 outside/，先拷一份现值，换入时单独点名。"""
        final = os.path.abspath(final)
        if os.path.commonpath([final, inst]) == inst:
            staged = os.path.join(self.stage, os.path.relpath(final, inst))
        else:
            outside = os.path.join(os.path.dirname(self.stage), "outside")
            os.makedirs(outside, exist_ok=True)
            staged = os.path.join(outside, f"{len(self.outside):03d}")
            self.outside.append((staged, final))
        os.makedirs(os.path.dirname(staged), exist_ok=True)   # 新实例的 state/ 是 scaffold 不建的
        # 暂存里还没有的，先把实例里的现值拷过来：没改动的文件就不写，换进实例时也就不换，实例里的那份连 inode 都不变。
        if not os.path.lexists(staged) and not os.path.islink(final) and os.path.isfile(final): shutil.copy2(final, staged)
        return staged

    def reroot(self, stage, inst):
        """scaffold 是对着暂存目录跑的，生成文件里写进去的是暂存目录的路径（服务文件、钩子命令、守则）：换成实例目录的。只动暂存里的普通文件。"""
        old, new = stage.encode(), inst.encode()
        for d, dirs, files in os.walk(stage, followlinks=False):
            dirs[:] = [x for x in dirs if not os.path.islink(os.path.join(d, x))]
            for name in files:
                p = os.path.join(d, name)
                if os.path.islink(p) or not os.path.isfile(p): continue
                try:
                    with open(p, "rb") as f: data = f.read()
                    if old not in data: continue
                    text = data.replace(old, new).decode("utf-8")
                except (OSError, UnicodeDecodeError): continue
                self.confirm_parents(os.path.dirname(stage), p)   # 写之前把这个文件要经过的每一级上级从暂存的持有目录逐级打开确认，不经过软链
                fsio.write(p, text, mode=os.stat(p).st_mode & 0o7777)

    @staticmethod
    def same_entry(a, b):
        """两份是不是同一个东西：内容一样的普通文件，或者指向一样的软链。"""
        return journal.same(a, b)

    def commit_stage(self, holder, inst):
        """把暂存目录里和实例不一样的条目逐个换进实例（rename）。先定好要换哪些，在实例里写下换入日志，再动手：
        被覆盖的先备份（普通文件和软链打硬链接，不复制；目录拷一份），写下换入日志，换一条记一笔，全部换完删日志。
        中途失败、进程被杀，都按这本日志倒着还原（rollback_journal）：回滚只用 rename 把备份换回去，磁盘满的时候也还原得回去。
        current 排到最后才切，而且是原子的一下：新的 release 目录整个落地了才轮到它，任何时候被杀，current 指着的都是
        一个完整的 release（服务单元起 bridge 之前还会调 scripts/recover_install.py 按日志回滚）。
        记录是回滚的唯一依据：没记的绝不删，备份找不到了的那一条也不删。
        实例里原来有、暂存里没有的（比如 scaffold 清掉的旧 release）不删。没还原回去的说明马上打出来，记进 self.rollback_left：
        换入抛错往外走的时候它也带得出去，收尾和中止时据此说清还留下了什么。"""
        stage, backup = self.stage, os.path.join(holder, "backup")
        entries = []          # {"staged", "final", "bak", "kind", "whole", "sha"}：kind 是 file/link/dir 或 None（原来没有），newdir 是这次新建的上级目录；sha 是原来那份的内容指纹
        is_dir = journal.is_tree

        def add(staged, final, whole=False):
            missing, p = [], os.path.dirname(final)
            while p and not os.path.isdir(p): missing.append(p); p = os.path.dirname(p)
            for d in reversed(missing): entries.append({"final": d, "bak": None, "kind": "newdir"})
            had = os.path.lexists(final)
            kind = ("dir" if is_dir(final) else "link" if os.path.islink(final) else "file") if had else None
            entries.append({"staged": staged, "final": final, "kind": kind, "whole": whole, "bak": None, "sha": None})
            if had: entries[-1].update(bak=os.path.join(backup, f"{len(entries) - 1:04d}-{os.path.basename(final)}"), sha=journal.digest(final))

        # 换入的每一条都是实例里的路径：普通文件按内容比，scaffold 自己的软链（current、指向 current/… 的）按软链比、按软链换；rename 都在同一个文件系统里
        def plan(staged, final):
            if os.path.islink(staged) or os.path.isfile(staged):
                if not self.same_entry(staged, final): add(staged, final)
            elif is_dir(final):
                for name in sorted(os.listdir(staged)): plan(os.path.join(staged, name), os.path.join(final, name))
            else: add(staged, final, whole=True)

        def back_up(e):
            """备份都在写日志之前做好：日志里有的条目，备份一定已经在了。普通文件和软链打硬链接，目录拷一份，都不占换入那一刻的磁盘。"""
            final, bak = e["final"], e["bak"]
            if bak is None: return
            if e["kind"] == "dir": shutil.copytree(final, bak, symlinks=True)
            else:
                try: os.link(final, bak, follow_symlinks=False)
                except OSError: shutil.copy2(final, bak, follow_symlinks=False)   # 这个文件系统不给打硬链接

        def swap(e):
            """换一条。原来是目录的（或整目录换进来时原位置是文件）先挪掉，其余 rename 一步换掉，中间没有缺口。
            current 不一样：软链先建在临时名上，再 rename 过去（ln -s 到临时名再 rename）；临时名动手前就记进日志。"""
            final = e["final"]
            self.confirm_parents(inst, final)   # 动手前把 final 的每一级上级再逐级确认一遍：哪一级成了软链就拒（wfpath.WriteRefused），不经过软链换入
            if e["kind"] == "newdir": os.mkdir(final); return
            if e["kind"] == "dir" or (e["whole"] and os.path.lexists(final) and not is_dir(final)): journal.drop(final)
            if final == cur:
                e["tmp"] = tmp = os.path.join(inst, f".current.{os.getpid()}.lnk")
                if os.path.lexists(tmp): os.unlink(tmp)
                record()
                os.symlink(os.readlink(e["staged"]), tmp)
                os.rename(tmp, final)
                return
            os.rename(e["staged"], final)

        jpath, cur = journal.path(inst), os.path.join(inst, "current")
        def record():
            fsio.write_json(jpath, {"inst": inst, "backup": backup, "entries": [{k: v for k, v in e.items() if k != "staged"} for e in entries]})

        for staged, final in self.outside: plan(staged, final)
        plan(stage, inst)
        # current 排到最后：它前面的都落地了（新的 release 目录是完整的）才切它。任何时候被杀，current 指着的都是一个完整的 release
        entries.sort(key=lambda e: e["final"] == cur)
        # 换入这一下不许被打断：Ctrl-C、挂断先挡住，换完（或还原完）再放出来。不在主线程里挡不住就不挡。
        mask = None
        try:
            sigs = [getattr(signal, s) for s in ("SIGINT", "SIGHUP") if hasattr(signal, s)]
            if sigs: mask = (signal.pthread_sigmask(signal.SIG_BLOCK, sigs), sigs)
        except (ValueError, OSError): mask = None
        done = False
        try:
            for e in entries: back_up(e)
            record()
            for e in entries:
                swap(e)
                e["done"] = True
                record()
            os.unlink(jpath)
            done = True
        except BaseException:
            self.rollback_journal(inst)
            raise
        finally:
            if mask:
                try: signal.pthread_sigmask(signal.SIG_SETMASK, mask[0])
                except KeyboardInterrupt:
                    if not done: raise        # 换入成功那一刻按下的 Ctrl-C：实例已经完整，不算中断

    def rollback_journal(self, inst):
        """按实例里的换入日志倒着还原，只用 rename，每还原一条记一笔（回滚自己被打断，下次靠它和 sha 接着还原）。
        没还原的条目备份还在的，日志留着，下次运行开头接着还原；备份都没了的只留下上面的说明（说清备份在哪），日志删掉。
        日志不合格的（有 broken）一个文件都不动：交给下次开头的 recover_journal 报给主人。"""
        j = journal.read(inst)
        if not j or j.get("broken"): return
        why_text = lambda why: self.T("setup.rollback_backup_missing") if why == "backup_missing" else why
        left = journal.rollback(j["entries"], lambda e, why: self.note_rollback(self.T("setup.rollback_failed", path=e["final"], why=why_text(why))),
                                journal.marker(inst, j, self.note_rollback, self.T))
        if not left or not all(e.get("bak") is None or os.path.lexists(e["bak"]) for e, _why in left):
            try: os.unlink(journal.path(inst))
            except OSError as e: self.note_rollback(self.T("setup.rollback_failed", path=journal.path(inst), why=plain_error(e)))

    def recover_journal(self, inst):
        """实例里有上次被打断的换入留下的日志：先按它回滚，还原不了就不动实例。"""
        found, left = journal.recover(inst, self.say, lambda text: self.say(text, error=True), self.T)
        if left: raise StepFailure(self.T("setup.journal_unrecovered"), self.T("setup.journal_unrecovered_how"))

    def lock_instance(self, inst):
        """向导和 scaffold 锁的是同一个东西：实例目录本身（不锁暂存副本），从进实例拿到收尾。
        拿不到就是另一个安装/升级正在跑。新实例的目录这里先建出来（空的）才有得锁，没做成时撤掉。"""
        self.inst_dir, self.inst_made = inst, not os.path.lexists(inst)
        try: os.makedirs(inst, exist_ok=True)
        except OSError as e:
            raise StepFailure(self.T("setup.stage_failed", path=os.path.dirname(inst), why=plain_error(e)), self.T("setup.mkdir_failed_how")) from e
        try:
            self.inst_lock = os.open(inst, os.O_RDONLY)
            fcntl.flock(self.inst_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.close_lock()
            raise StepFailure(self.T("setup.lock_busy", instance=inst), self.T("setup.lock_busy_how")) from None
        except OSError: pass   # 这种文件系统不支持锁

    def close_lock(self):
        if getattr(self, "inst_lock", None) is not None:
            try: os.close(self.inst_lock)
            except OSError: pass
            self.inst_lock = None
        made, inst = getattr(self, "inst_made", False), getattr(self, "inst_dir", "")
        self.inst_made = False
        if made and os.path.isdir(inst) and not os.listdir(inst):
            try: os.rmdir(inst)     # 这次为了加锁才建的空目录：没做成就不留下
            except OSError: pass

    def clean_residue(self, inst):
        """上次被打断的运行留下的暂存目录（实例旁边的 .<名字>.yb-setup-* 和实例里面的 .yb-setup-*）清掉。
        排在按日志回滚之后：备份在暂存目录里，回滚完它才没用。别的实例的暂存目录不动。
        日志自己的临时文件（.yb-setup-journal.json.<hex>.tmp，名字也以 .yb-setup- 开头）是写了一半的旧进度、不是目录：
        开头的 recover() 已经清过，这里跳过它，不拿它当目录删（会报 NotADirectoryError）。"""
        name = os.path.basename(inst.rstrip(os.sep)) or "inst"
        for d, prefix in ((os.path.dirname(inst), f".{name}.yb-setup-"), (inst, ".yb-setup-")):
            try: names = os.listdir(d)
            except OSError: continue
            for n in names:
                if not n.startswith(prefix) or journal.own_tmp().fullmatch(n): continue
                p = os.path.join(d, n)
                try: shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.unlink(p)
                except OSError as e: self.say(self.T("setup.rollback_failed", path=p, why=plain_error(e)), error=True)
                else: self.say(self.T("setup.residue_cleaned", path=p))

    def note_rollback(self, why):
        """一条没还原回去的说明：马上打出来，也记着；收尾和中止时据此说清还留下了什么。"""
        self.rollback_left.append(why)
        self.say(why, error=True)

    def after_failed_generate(self, holder, workdir, workdir_preexisted):
        """生成没成：实例没动过。撤掉暂存目录和这次新建的工作目录；
        有没还原回去的（换入中途失败又没写回）才留下暂存目录里的备份，好让人找回。"""
        if not workdir_preexisted:
            try: os.rmdir(workdir)
            except OSError: pass
        if not holder: return
        if self.rollback_left:
            self.say(self.T("setup.rollback_backup_kept", path=os.path.join(holder, "backup")), error=True)
            return
        try: shutil.rmtree(holder)
        except OSError as e: self.say(self.T("setup.rollback_failed", path=holder, why=plain_error(e)), error=True)

    def confirm_parents(self, root, final):
        """动手（换入的 rename、mkdir，往暂存里写）之前，把 final 的每一级上级目录再逐级确认一遍（wfpath.open_rel：从 root 一级一级 O_NOFOLLOW 打开）：
        预检之后哪一级被换成软链就拒（wfpath.WriteRefused），rename、mkdir、写文件不经过软链。root 是实例、实例锁又在手上时从锁句柄打开，
        别的 root（暂存的持有目录）只打开它自己；root 之外的路径从 / 逐级打开。"""
        final, base = os.path.abspath(final), os.path.abspath(root)
        rel = os.path.relpath(os.path.dirname(final), base)
        if ".." not in rel.split(os.sep) and base == self.inst_dir and self.inst_lock is not None: rfd, mine = self.inst_lock, False
        else: rfd, mine = (wfpath.root_fd_of(base) if ".." not in rel.split(os.sep) else wfpath.open_dir_fd(os.sep)), True   # 别的根：只打开它自己
        try:
            if ".." in rel.split(os.sep): pfd = wfpath.open_dir_fd(os.path.dirname(final))   # root 之外的路径：从 / 逐级打开
            else: pfd = wfpath.open_rel(rfd, rel)[0]
            os.close(pfd)
        finally:
            if mine: os.close(rfd)

    def write_why(self, e, inst=""):
        """写入层（wfpath 的逐级助手）为什么拒，按类翻译成给主人看的一句：卡在哪一级（相对实例根的拼回完整路径）、它指向哪里。"""
        if not isinstance(e, wfpath.WriteRefused): return plain_error(e)
        where = e.where if os.path.isabs(e.where) or not inst else os.path.join(inst, e.where)
        return self.T("setup.write_kind." + e.kind, where=where, target=e.detail, nlink=e.detail)

    def write_credentials_if_changed(self, path, obj):
        """凭据只在内容变了或文件不存在时写；一创建就是 0600。没变时不重写文件。
        写和改权限都走 wfpath 的逐级助手：从实例根一级一级打开，任何一级上级目录是软链就拒（不往实例外写）；现有文件有硬链接也拒
        （fchmod 会连实例外同一个 inode 的那份一起改）。拒绝抛 wfpath.WriteRefused，盘上不变。"""
        old, root = self.read_json(path), (self.inst_dir or os.path.dirname(path))
        if old == obj and os.path.lexists(path):
            try:
                if os.stat(path, follow_symlinks=False).st_mode & 0o077: wfpath.fchmod_under(root, path, 0o600)
            except OSError: pass   # 这种文件系统不支持改权限：和以前一样只提醒不了
            return
        wfpath.write_atomic_under(root, path, json.dumps(obj, ensure_ascii=False), mode=0o600)

    def run_scaffold(self, inst, env=None):
        """生成只能由 scripts/scaffold.py 做。Ctrl-C 时子进程也收尾，不把它留成孤儿。"""
        argv = [sys.executable, os.path.join(ROOT, "scripts", "scaffold.py"), inst]
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=dict(env or self.env), stdin=subprocess.DEVNULL)
        try:
            out, err = p.communicate(timeout=600)
            return p.returncode, out or "", err or ""
        except KeyboardInterrupt:
            try: p.terminate()
            except OSError: pass
            try: p.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                try: p.kill()
                except OSError: pass
                p.wait()
            raise
        except subprocess.TimeoutExpired:
            try: p.kill()
            except OSError: pass
            out, err = p.communicate()
            return 124, out or "", (err or "") + " timeout"

    def scaffold_move_messages(self, report, stage, inst):
        """scaffold 在暂存目录里挪开的主人目录，换成实例里的最终路径后给向导输出。报告坏了不猜：没有挪开报告就没有这些行。"""
        def final(path):
            try:
                if os.path.commonpath([path, stage]) == stage:
                    return os.path.join(inst, os.path.relpath(path, stage))
            except (OSError, ValueError): pass
            return path
        rows = []
        try:
            with open(report, encoding="utf-8") as f: lines = f.readlines()
        except FileNotFoundError: return []
        for line in lines:
            try: row = json.loads(line)
            except ValueError: continue
            path, backup = str(row.get("path") or ""), str(row.get("backup") or "")
            if path and backup:
                rows.append(self.T("setup.scaffold_moved_aside", path=final(path), backup=final(backup)))
        return rows

    def default_workdir(self, inst, existing):
        if existing.get("workdir"): return str(existing["workdir"])
        parent = os.path.dirname(inst)
        sibling = os.path.join(os.path.dirname(parent), "work") if parent else ""
        if sibling and os.path.isdir(sibling): return sibling
        return parent or os.path.join(os.path.expanduser(self.env.get("HOME", "~")), "work")

    def current_release(self, inst):
        """current 现在指着的 release 名（scaffold 建成的链接 releases/<序号>-<提交>）；不是这种链接就是空串。"""
        try: target = os.readlink(os.path.join(inst, "current"))
        except OSError: return ""
        m = self.SCAFFOLD_CURRENT.fullmatch(target)
        return os.path.basename(target) if m else ""

    KEEP_RELEASES = 5

    def clean_releases(self, inst, prev=""):
        """装完后清旧 release：换入只添不删（实例里有、暂存里没有的条目不删），每次生成都建新 release，不清就一直堆。
        scaffold 建成的里只留最近 KEEP_RELEASES 个；current 指着的和回滚要用的那个（这次换入前 current 指的 prev）永远不删。
        只认 scaffold 起的名字，删只经 fsio.rmdir_under（严格在实例的 releases/ 之下，不经过软链）；别的条目、releases/ 自己不是普通目录，都不碰。
        清不掉不影响安装结果，只在输出里说一句。"""
        rel_dir = os.path.join(inst, "releases")
        try:
            if os.path.islink(rel_dir) or not os.path.isdir(rel_dir): return
            keep = {x for x in (self.current_release(inst), prev) if x}
            rows = sorted((int(n.split("-")[0]), n) for n in os.listdir(rel_dir)
                          if self.RELEASE_RE.fullmatch(n) and not os.path.islink(os.path.join(rel_dir, n)) and os.path.isdir(os.path.join(rel_dir, n)))
            keep |= {n for _, n in rows[-self.KEEP_RELEASES:]}
            left = [os.path.join(rel_dir, n) for _, n in rows if n not in keep and not fsio.rmdir_under(os.path.join(rel_dir, n), rel_dir, "old release")]
        except (OSError, ValueError): left = [rel_dir]   # 列目录这一步就没成：说清是哪一处没清
        if left: self.say(self.T("setup.release_cleanup_failed", lines="\n".join(left)), error=True)

    @staticmethod
    def service_running(inst):
        """服务心跳 5 分钟内还在写，按正在跑提示重启；读不了、写坏了都按看不出。"""
        try:
            with open(os.path.join(inst, "state", "heartbeat"), encoding="utf-8") as f: at = float(f.read().strip())
        except (OSError, ValueError): return False
        return time.time() - at < 300

    def step_generate(self):
        imd = self.data.get("im") or {}
        channel = imd.get("channel")
        inst = self.ask_instance()
        self.validate_instance_dir(inst)
        self.lock_instance(inst)
        self.recover_journal(inst)      # 上次被打断的换入：先按日志回滚到换入前，再谈别的
        self.clean_residue(inst)
        existing = self.read_existing_config(inst)
        # 凭据路径预检和写入用同一个字面（下面 vals 里放的、最后写凭据的都是它），不各自化简：带 . 或 .. 的在 link_check 里开工前就拒
        credential = self.credential_path(inst, channel, existing)
        # 开工前（下面要建工作目录和暂存）：实例里有 scaffold 没建的软链接就拒，实例一个字节不动
        self.link_check(inst, [credential])
        prev_release = self.current_release(inst)   # 这次换入前 current 指的 release：装完清旧时留着回滚用
        validation = imd.get("validation") or {}
        hints = imd.get("hints") or {}
        try:
            bot_name = existing.get("name") or validation.get("bot_name") or ("Assistant" if self.lang == "en" else "小助理")
            owner_name = existing.get("owner_name") or hints.get("owner_name") or self.env.get("USER") or ("Owner" if self.lang == "en" else "主人")
            vals = {
                "name": self.ask("name", "generate", "setup.name_prompt", default=bot_name),
                "owner_name": self.ask("owner_name", "generate", "setup.owner_name_prompt", default=owner_name),
                "workdir": os.path.abspath(self.expand(self.ask("workdir", "generate", "setup.workdir_prompt", default=self.default_workdir(inst, existing)))),
            }
            if os.path.lexists(vals["workdir"]) and not os.path.isdir(vals["workdir"]):
                raise StepFailure(self.T("setup.workdir_not_dir", path=vals["workdir"]), self.T("setup.workdir_not_dir_how"))
            if os.path.realpath(vals["workdir"]) == os.path.realpath(inst):
                raise StepFailure(self.T("setup.workdir_is_instance", path=vals["workdir"]), self.T("setup.workdir_is_instance_how"))
            if channel == "feishu":
                owner_default = existing.get("owner_open_id") or hints.get("owner_open_id") or ""
                vals["owner_open_id"] = self.ask("owner_open_id", "generate", "setup.owner_open_id_prompt", default=owner_default)
                vals["bot_open_id"] = self.ask("bot_open_id", "generate", "setup.bot_open_id_prompt", default=existing.get("bot_open_id") or validation.get("bot_open_id") or "")
                vals["feishu_credentials_file"] = credential
            else:
                vals["owner_userid"] = self.ask("owner_userid", "generate", "setup.owner_userid_prompt", default=existing.get("channels", {}).get("wecom", {}).get("owner_userid") or "")
                vals["credentials_file"] = credential
        except BaseException:
            raise

        workdir_preexisted = os.path.isdir(vals["workdir"])
        holder, committed = "", False
        try:
            try:
                os.makedirs(vals["workdir"], exist_ok=True)
            except OSError as e:
                raise StepFailure(self.T("setup.mkdir_failed", path=getattr(e, "filename", "") or vals["workdir"], why=plain_error(e)), self.T("setup.mkdir_failed_how")) from e
            self.stage, self.outside = "", []
            try:
                holder = self.open_stage(inst)
            except OSError as e:
                raise StepFailure(self.T("setup.stage_failed", path=os.path.dirname(inst), why=plain_error(e)), self.T("setup.mkdir_failed_how")) from e
            # 到这里为止实例还没动过。接下来所有要写的文件都落在暂存目录里。
            self.copy_into(inst, self.stage, holder, top=True)
            self.assert_no_links(self.stage)
            cfg = self.make_config(inst, vals)
            updates = json_diff(existing, cfg) if existing else (cfg if cfg else MISSING)
            if updates is not MISSING and updates:
                fsio.patch_json(os.path.join(self.stage, "config.json"), updates)
            self.say(self.T("setup.generating"))
            scaffold_env = dict(self.env)
            move_report = os.path.join(holder, "scaffold-moves.jsonl")
            scaffold_env["YB_SCAFFOLD_REPORT"] = move_report
            if self.scaffold_runner:
                got = self.scaffold_runner(self.stage, scaffold_env)
                if isinstance(got, subprocess.CompletedProcess): rc, out, err = got.returncode, got.stdout, got.stderr
                elif isinstance(got, (tuple, list)): rc, out, err = (list(got) + [0, "", ""])[:3]
                else: rc, out, err = int(bool(got) is False), "", ""
            else:
                rc, out, err = self.run_scaffold(self.stage, scaffold_env)
            if rc:
                why = redact((err or out or "").strip()[-1000:], self.secrets)
                raise StepFailure(self.T("setup.scaffold_failed", why=why), self.T("setup.scaffold_failed_how"))
            move_messages = self.scaffold_move_messages(move_report, self.stage, inst)
            self.reroot(self.stage, inst)
            runtime_file = os.path.join(inst, "state", "runtime.json")
            runtime = self.read_json(runtime_file)
            ctrl = {"agent": self.data["controller"]["agent"]}
            if self.data["controller"].get("model"): ctrl["model"] = self.data["controller"]["model"]
            if runtime.get("ctrl") != ctrl:
                runtime["ctrl"] = ctrl
                fsio.write_json(self.staged_path(runtime_file, inst), runtime, indent=1)
            cat_file = os.path.join(inst, "state", "agents-models.json")
            cat = self.read_json(os.path.join(self.tmp.name, "agents-models.json"))
            agent_name = self.data["controller"]["agent"]
            ctrl_model = self.data["controller"].get("model") or ""
            cat["default_agent"] = agent_name
            if ctrl_model:
                cat.setdefault("defaults", {})[agent_name] = {"model": ctrl_model, "effort": "", "ts": time.time()}
            old_cat = self.read_json(cat_file)
            if ctrl_model:
                old_default = ((old_cat.get("defaults") or {}).get(agent_name) or {})
                if (isinstance(old_default, dict) and old_default.get("model") == ctrl_model
                        and str(old_default.get("effort") or "") == ""):
                    cat.setdefault("defaults", {})[agent_name] = copy.deepcopy(old_default)
            merged = copy.deepcopy(old_cat)
            merged.setdefault("agents", {}).update(cat.get("agents") or {})
            merged.setdefault("defaults", {}).update(cat.get("defaults") or {})
            merged["default_agent"] = agent_name
            if merged != old_cat: fsio.write_json(self.staged_path(cat_file, inst), merged, indent=1)
            # 全部生成成功，才开始换进实例。
            try:
                self.commit_stage(holder, inst)
            except (OSError, ValueError) as e:
                raise StepFailure(self.T("setup.commit_failed", path=getattr(e, "filename", "") or inst, why=self.write_why(e, inst) if isinstance(e, ValueError) else plain_error(e)), self.T("setup.commit_failed_how")) from e
            committed = True
            # 凭据不进暂存目录（暂存里不留明文）：换入完成后直接写进实例，一创建就是 0600。
            # 飞书的应用配置（实例自己的 lark-cli 目录，带着密钥）也在换入之后才写；写不成按生成失败报，实例其余部分已经换好
            credential_path = vals.get("feishu_credentials_file") if channel == "feishu" else vals.get("credentials_file")
            creds = imd.get("credentials") or {}
            obj = ({"app_id": creds.get("app_id"), "app_secret": getattr(self, "_feishu_secret", "")} if channel == "feishu"
                   else {"bot_id": creds.get("bot_id"), "secret": getattr(self, "_wecom_secret", "")})
            try: self.write_credentials_if_changed(credential_path, obj)
            except ValueError as e:   # 写入层拒了（预检之后有人换了软链或硬链接进来）：实例外的文件没动
                raise StepFailure(self.T("setup.credentials_refused", path=credential_path, why=self.write_why(e, inst)), self.T("setup.credentials_failed_how")) from e
            except OSError as e:
                raise StepFailure(self.T("setup.credentials_failed", path=credential_path, why=plain_error(e)),
                                  self.T("setup.credentials_failed_how")) from e
            if channel == "feishu": self.note_lark_login(inst, self.configure_feishu(getattr(self, "_feishu_creds", {}) or {}, inst))
        except KeyboardInterrupt:
            if not committed:
                self.after_failed_generate(holder, vals["workdir"], workdir_preexisted)
                raise
        except StepFailure:
            self.after_failed_generate(holder, vals["workdir"], workdir_preexisted)
            raise
        except Exception as e:
            self.after_failed_generate(holder, vals["workdir"], workdir_preexisted)
            raise StepFailure(self.T("setup.generate_error", why=plain_error(e)), self.T("setup.generate_error_how")) from e
        for message in move_messages: self.say(message)
        self.say(self.T("setup.generated", instance=inst))
        self.clean_releases(inst, prev_release)
        if self.service_running(inst): self.say(self.T("setup.generated_restart"))
        if holder:
            try: shutil.rmtree(holder)
            except OSError as e: self.say(self.T("setup.rollback_failed", path=holder, why=plain_error(e)), error=True)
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
            text = upgrade.deps_text(miss, self.lang, sysreq.os_id())
            self.say(self.T("setup.health_missing", missing=text), error=True)
            self.say(self.T("setup.health_missing_how"), error=True)
        else:
            self.say(self.T("setup.health_ok"))
        note = sysreq.warning_sentence(self.lang, sysreq.node_warnings(which=lambda c: self.which(c), run=lambda argv: self.run_cmd(argv)))
        if note: self.say(note)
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
                self.say(tr(self.locale_lang() if step == "language" else self.lang, "setup.step", step=step))   # 问语言那一步还没定语言：横幅按系统语言显示
                fn()
                return True
            except StepFailure as e:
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
        old_hup = MISSING
        if hasattr(signal, "SIGHUP"):
            def hup(_sig, _frame): raise KeyboardInterrupt()
            try: old_hup = signal.signal(signal.SIGHUP, hup)
            except (ValueError, OSError): old_hup = MISSING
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
        except StepAbort as e:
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
            self.say(self.T("setup.unexpected_error", why=plain_error(e)), error=True)
            self.say(self.T("setup.unexpected_error_how"), error=True)
            return self.data
        finally:
            if old_hup is not MISSING:
                try: signal.signal(signal.SIGHUP, old_hup)
                except (ValueError, OSError): pass
            self.close()


def run(answers=None, **kw):
    """给测试和嵌入调用：answers 是 dict；im_validator(channel, creds, context) 可注入本地假 IM。"""
    for alias in ("validator", "im_validate", "validate_im"):
        if alias in kw and "im_validator" not in kw: kw["im_validator"] = kw.pop(alias)
    kw.setdefault("interactive", False)
    wiz = Wizard(answers=answers or {}, **kw)
    return wiz.run()


def warn_answers_file_mode(path, answers):
    """--answers 文件权限宽于 0600 时提醒；不拦安装。读不了权限就不猜。"""
    try: mode = stat.S_IMODE(os.stat(os.path.expanduser(path)).st_mode)
    except OSError: return
    if not mode & 0o077: return
    loc = str(AnswerBook(answers).peek("language", "language") or os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "").lower()
    lang = "en" if loc.startswith("en") else "zh"
    shown = os.path.expanduser(path)
    print(tr(lang, "setup.answers_mode_wide", path=shown, mode=format(mode, "04o"), command="chmod 600 " + shlex.quote(shown)), file=sys.stderr, flush=True)


def main(argv=None, **kw):
    import argparse
    p = argparse.ArgumentParser(description="Yonty Bot setup wizard")
    p.add_argument("--answers", help="JSON object or path to a JSON file")
    ns = p.parse_args(argv)
    answers_path = ""
    try:
        inline = False
        if ns.answers == "-":
            answers = parse_answers(sys.stdin.read())
        else:
            inline = bool(ns.answers and not os.path.exists(os.path.expanduser(ns.answers)))
            answers_path = ns.answers if ns.answers and not inline else ""
            answers = load_answers(ns.answers) if ns.answers else {}
    except ValueError as e:
        print("answers JSON invalid / 答案 JSON 不对: " + str(e), file=sys.stderr)
        return 2
    if inline and answers_have_secret(answers):
        print("answers secret refused inline / 行内 JSON 不收 secret：请写到文件再用 --answers 路径，或用 --answers - 从 stdin 喂", file=sys.stderr)
        return 2
    if answers_path: warn_answers_file_mode(answers_path, answers)
    try:
        wiz = Wizard(answers=answers, interactive=not ns.answers, **kw)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    result = wiz.run()
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
