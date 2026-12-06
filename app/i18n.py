#!/usr/bin/env python3
"""中英双语地基：文案表、协议词别名、实例语言。

Input:  同目录 config.json 的顶层 language（缺省 zh）；调用方给的语言、文案键和命名参数
Output: tr() 的一种语言文案；canon() 的稳定英文协议标识；label() 的当前语言写法；language() 的 zh/en
Pos:    运行代码的双语地基。agents.py 的自动发现与模型清单文案已接入；其余模块迁移时按仓库约定经 tk./br. 取配置和本模块
"""
import json
import os
import string

LANGS = ("zh", "en")
TEXT = {
    "model.current": {
        "zh": "{who}：{agent} · {model}{effort}",
        "en": "{who}: {agent} · {model}{effort}",
    },
    "model.live_tasks": {"zh": "在干的任务：{items}", "en": "Active tasks: {items}"},
    "model.effort": {"zh": " · 思考 {effort}", "en": " · effort {effort}"},
    "model.usage": {
        "zh": "换：`/model 主控 opus xhigh`、`/model 短名#N agy`、`/model 主控 默认`",
        "en": "Change: `/model controller opus xhigh`, `/model short-name#N agy`, `/model controller default`",
    },
    "model.no_chat_adapter": {
        "zh": "{agent} 的适配器还不能做{who}的对话轮，{who}先不换智能体；模型和思考档可以换",
        "en": "The {agent} adapter cannot run {who} chat turns yet, so {who} keeps its agent; model and effort can still change",
    },
    "model.not_configured": {
        "zh": "没配 {agent}（config.json 的 tasks.agents.{agent}）",
        "en": "{agent} is not configured (tasks.agents.{agent} in config.json)",
    },
    "model.not_installed": {
        "zh": "{agent} 在这台机器上没装好，先不换",
        "en": "{agent} is not installed correctly on this machine; keeping the current agent",
    },
    "model.changed": {
        "zh": "{who}换成 {agent} · {model}{effort}，下一轮生效。",
        "en": "{who} now uses {agent} · {model}{effort}; it takes effect on the next turn.",
    },
    "model.no_such_target": {
        "zh": "没有 {target}：写 主控，或任务的 短名#N",
        "en": "No {target}: use controller, or a task short-name#N",
    },
    "model.bad_word": {
        "zh": "看不懂“{word}”：写智能体、模型名或思考档，或者写 默认",
        "en": "Cannot understand {word!r}: use an agent, model, effort level, or default",
    },
    "agents.no_model": {"zh": "还没选模型", "en": "no model chosen yet"},
    "agents.choose": {"zh": "发 {command} 定一个；可选：{choices}", "en": "run {command} to choose one; options: {choices}"},
    "agents.disabled": {"zh": "主人关掉了（config.json 的 tasks.agents.{name} 是 false）", "en": "disabled by the owner (config.json tasks.agents.{name} is false)"},
    "agents.not_installed": {"zh": "没装（PATH 里找不到 {bin}）", "en": "not installed ({bin} is not on PATH)"},
    "agents.not_configured": {"zh": "没配 {name}：不支持自动发现，要在 config.json 的 tasks.agents.{name} 写配置", "en": "{name} is not configured: automatic discovery is not supported; configure tasks.agents.{name} in config.json"},
    "agents.missing_config": {"zh": "配置缺 {missing}", "en": "configuration is missing {missing}"},
    "agents.not_logged_in": {"zh": "装了但没登录", "en": "installed but not logged in"},
    "agents.unusable": {"zh": "装了但用不了{tail}", "en": "installed but unusable{tail}"},
    "agents.not_ready": {"zh": "程序或运行环境没准备好", "en": "the program or runtime environment is not ready"},
    "agents.config_wins": {"zh": "配置文件里已经写了 model，以它为准；这次没改。当前是 {model}", "en": "config.json already sets model, so it wins; nothing was changed. Current model: {model}"},
    "agents.bad_model": {"zh": "{model} 不在 {label} 的模型清单里；可选：{choices}", "en": "{model} is not in the {label} model list; options: {choices}"},
    "agents.bad_effort": {"zh": "思考档只能是：{efforts}", "en": "thinking level must be one of: {efforts}"},
    "agents.unsupported_default": {"zh": "{label} 不支持自动发现和 /agents default，要在 config.json 里写 model", "en": "{label} does not support automatic discovery or /agents default; set model in config.json"},
    "agents.default_saved": {"zh": "{label} 定下了 {model}{effort}。存在实例 state 里，config.json 没改。", "en": "{label} is now set to {model}{effort}. It is stored in the instance state; config.json was not changed."},
    "agents.refreshed": {"zh": "模型清单重查好了。", "en": "Model lists refreshed."},
    "agents.models_usage": {"zh": "写法：/agents models [名字]｜/agents default 名字 模型 [思考档]｜/agents refresh", "en": "Usage: /agents models [name] | /agents default name model [thinking-level] | /agents refresh"},
    "agents.unknown": {"zh": "没有这个 Agent：{name}", "en": "unknown agent: {name}"},
    "agents.models_total": {"zh": "模型（共 {total} 个）：", "en": "models ({total} in total):"},
    "agents.more": {"zh": "只列前 {shown} 个", "en": "showing the first {shown}"},
    "agents.efforts": {"zh": "思考档：{efforts}", "en": "thinking levels: {efforts}"},
    "agents.set_command": {"zh": "定模型：/agents default {name} <模型>", "en": "choose a model: /agents default {name} <model>"},
    "agents.paid": {"zh": "付费", "en": "paid"},
    "agents.price_unknown": {"zh": "价格未知", "en": "price unknown"},
    "agents.subscription": {"zh": "走订阅额度", "en": "uses the subscription quota"},
    "agents.subscription_usage": {"zh": "走订阅额度，用量看 /usage", "en": "uses the subscription quota; see /usage"},
    "agents.available": {"zh": "可用", "en": "available"},
    "agents.builtin": {"zh": "内置，模型和思考档按 /model 或它自己的设置", "en": "built in; model and thinking level follow /model or its own setting"},
    "agents.timeout": {"zh": "{cmd} 超过 {secs} 秒没回话", "en": "{cmd} did not answer within {secs} seconds"},
    "agents.choice_need_prefer": {"zh": "--prefer 要写推荐用的智能体", "en": "--prefer must name the recommended agent"},
    "agents.choice_bad_do": {"zh": "--do 只能是 list 或 choose", "en": "--do must be list or choose"},
    "agents.bad_assignment": {"zh": "{kind} 要写成 名字=值，几个用逗号分开：{value}", "en": "write {kind} as name=value, comma-separated: {value}"},
    "agents.not_in_repo": {"zh": "{label} 的配置不含这个仓库（{repo}）", "en": "{label} is not configured for this repository ({repo})"},
    "agents.model_unknown": {"zh": "{model} 不在 {label} 的模型清单里", "en": "{model} is not in {label}'s model list"},
    "agents.model_not_allowed": {"zh": "{model} 不符合代办规则：只有免费模型、订阅制清单内模型，或主人已定的默认模型", "en": "{model} is not allowed for delegated use: only a free model, a listed subscription model, or the owner's chosen default qualifies"},
    "agents.choice_reason": {"zh": "{name}：{why}", "en": "{name}: {why}"},
    "agents.choice_note": {"zh": "推荐 {recommended}，实际用 {agent}，因为{why}", "en": "recommended {recommended}; using {agent} because {why}"},
    "agents.choice_none": {"zh": "没有可用的智能体：{reasons}", "en": "no usable agent: {reasons}"},
    "ops.agents.help": {"zh": "智能体可用清单和按顺序选用（只读，不触发探测）", "en": "list usable agents and choose one in order (read-only; never probes)"},
    "ops.agents.do": {"zh": "list 列全部；choose 按推荐和备选选一家", "en": "list shows all; choose picks one in order"},
    "ops.agents.prefer": {"zh": "优先推荐用的智能体（choose 必填）", "en": "preferred agent (required for choose)"},
    "ops.agents.fallback": {"zh": "备选智能体，几个用逗号分开", "en": "fallback agents, comma-separated"},
    "ops.agents.repo": {"zh": "项目短名：查这家的配置是否含这个仓库", "en": "project short name: check whether the agent is configured for this repository"},
    "ops.agents.model": {"zh": "指定模型，写成 名字=模型，几个用逗号分开", "en": "model overrides as name=model, comma-separated"},
    "ops.agents.effort": {"zh": "指定思考档，写成 名字=档，几个用逗号分开", "en": "effort overrides as name=effort, comma-separated"},
    "ops.outbox_wait": {"zh": "写进发件箱了，但还没等到服务的回执。别重复提交，过一会儿再看。", "en": "the request was written to the outbox, but the service reply has not arrived; do not resubmit yet—check again later"},
}

# 协议词只存稳定英文标识；中文现状、英文写法和遗留写法都是别名。legacy 留空也要有这一栏：旧状态里的写法永久认。
PROTOCOL_ALIASES = {
    "layer": {
        "ctrl": {"zh": ["主控"], "en": ["controller"], "legacy": ["control"]},
    },
    "reset": {
        "reset": {"zh": ["默认"], "en": ["default"], "legacy": []},
    },
}


def _fields(text):
    return {part[1].split(".", 1)[0].split("[", 1)[0] for part in string.Formatter().parse(text) if part[1] is not None}


def validate():
    """词表自检：键有且只有 zh/en，同一键两种语言的命名占位符一致。数据错了当场报错，不靠运行时碰运气。"""
    bad = []
    for key, row in TEXT.items():
        if set(row) != set(LANGS):
            bad.append(f"{key}: 语言是 {sorted(row)}")
            continue
        zh, en = _fields(row["zh"]), _fields(row["en"])
        if zh != en: bad.append(f"{key}: 占位符 zh={sorted(zh)} en={sorted(en)}")
        if "" in zh: bad.append(f"{key}: 不能用位置占位符")
    if bad: raise ValueError("i18n TEXT 写坏了：" + "；".join(bad))


def tr(lang, key, **params):
    """取一条文案。缺键、缺语言、缺参数都报错，不静默退回键名或另一种语言。"""
    try: row = TEXT[key]
    except KeyError as e: raise KeyError(f"i18n 没有这个文案键：{key}") from e
    try: text = row[lang]
    except KeyError as e: raise KeyError(f"i18n 文案 {key} 没有语言 {lang!r}") from e
    try: return text.format(**params)
    except KeyError as e: raise KeyError(f"i18n 文案 {key} 缺参数 {e.args[0]!r}") from e


def canon(ns, value):
    """协议词的 canonical、英文别名、中文现状或遗留别名 -> 稳定英文标识；认不出返回 None，由调用方报错。"""
    table = PROTOCOL_ALIASES[ns]
    if not isinstance(value, str): return None
    word = value.strip().lower()
    if not word: return None
    for ident, row in table.items():
        words = [ident, *row.get("zh", []), *row.get("en", []), *row.get("legacy", [])]
        if word in {x.lower() for x in words}: return ident
    return None


def label(ns, ident, lang):
    """稳定英文标识 -> 这个语言里给人看的写法。缺语言或缺标识同样报错。"""
    try: row = PROTOCOL_ALIASES[ns][ident]
    except KeyError as e: raise KeyError(f"i18n 协议词 {ns}/{ident} 不存在") from e
    try: return row[lang][0]
    except (KeyError, IndexError) as e: raise KeyError(f"i18n 协议词 {ns}/{ident} 没有语言 {lang!r}") from e


def load_config(path=""):
    """照 bridge.py/tasks.py 的位置约定读实例配置：代码旁边的 config.json。测试可显式给路径。"""
    p = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(p, encoding="utf-8") as f: return json.load(f)


def language(cfg=None):
    """实例语言：只许 zh/en，缺省 zh；写别的值当场报错（scaffold 也会先拦）。"""
    cfg = load_config() if cfg is None else cfg
    lang = cfg.get("language", "zh")
    if lang not in LANGS: raise ValueError(f"config.json 的 language 只许是 zh 或 en，现在是 {lang!r}")
    return lang


validate()
