#!/usr/bin/env python3
"""议题草稿脱敏的兜底（约定 9）：私人路径和密钥类的串换成记号或打码。自动更新批 A、批 B 共用这一份。

Input:  一格文字；实例语言；要换成记号的目录（实例目录、源码目录，不给就不换）。说明那一格本来只由写死的句子和结构化字段拼，这里只是兜底
Output: 换好的文字。网址、飞书的 ID、@用户名换成记号；实例目录、源码目录、家目录换成各自的记号；别的绝对路径整段换成 <路径>，带空格、冒号、
        括号的也整段吃掉、不留后半段；token= / key: / Authorization: 后面的值遮到行尾，单独的 Bearer / Basic 也是；单独出现的常见令牌
        （sk-…、ghp_…、github_pat_…、AKIA…、xox?-… 这些）和私钥块打码
Pos:    纯函数，只认形状：不读盘、不联网、不写文件。updates.scrub 调它；批 A 合并后 agent_updates 的议题草稿也调它。
        认不出的一律不归它管：没有固定形状的原文（聊天内容、主人名字、任务内容）本来就不进草稿，不靠这里挡
"""
import importlib.util, os, re

ROOT = os.path.dirname(os.path.abspath(__file__))
MASK = "***"
SEG = r"[\w.\-~@+%]+"   # 路径的一段
GAP = r"[ \t():]"       # 一条路径里段和段之间可能夹着的：空格、冒号、括号（换行不算：两行里的两条路径不并成一条）
# 绝对路径：从 / 起一段或几段。中间夹着空格、冒号、括号、再接上一个词和下一段的（/srv/private dir/x、/srv/paren(dir)/x）算同一条路径，整段吃掉
PATH = re.compile(r"(?<![\w<>.\-])/" + SEG + r"(?:(?:" + GAP + r"+[\w.\-~@+%]*" + GAP + r"*)?/" + SEG + r")*/?")
URL = re.compile(r"https?://\S+")
TILDE = re.compile(r"(?<![\w<>.\-])~(?=/)")
FEISHU_ID = re.compile(r"\b(?:ou|oc|om|on)_\w{4,}")
USER = re.compile(r"(?<![\w@])@[\w.\-]{2,}")
# token=…、key: …、"api_key": "…"、Authorization: …：名字后面到行尾整段遮掉
NAMED = re.compile(r"((?:token|key|secret|passw(?:or)?d|authorization)[\w-]*[\"']?\s*[=:]\s*)[^\n]*", re.I)
AUTH = re.compile(r"(\b(?:bearer|basic)\s+)\S+", re.I)
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)")
# 单独出现的常见令牌：认前缀加足够长的主体
TOKEN = re.compile("|".join((
    r"(?<![\w-])sk-[A-Za-z0-9_\-]{6,}",                                        # OpenAI、Anthropic 风格
    r"\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_[A-Za-z0-9_]{16,}",            # GitHub
    r"\bA[SKB]IA[0-9A-Z]{16}\b",                                                # AWS 的访问密钥 ID
    r"\bxox[abposr]-[0-9]{8,}-[A-Za-z0-9-]{8,}",                                # Slack
    r"\bAIza[0-9A-Za-z_\-]{30,}",                                               # Google 的 API key
    r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}",       # JWT
)))


_i18n = None


def _tr(key, lang):
    """记号的写法从词表取（跟着实例语言）。词表读不了也不静默：照样抛错。"""
    global _i18n
    if _i18n is None:
        spec = importlib.util.spec_from_file_location("fcb_i18n_scrub", os.path.join(ROOT, "i18n.py"))
        _i18n = importlib.util.module_from_spec(spec); spec.loader.exec_module(_i18n)
    return _i18n.tr(lang, key)


def scrub(text, lang="zh", instance=None, source=None):
    """一格文字换好记号、打好码再返回。instance、source 是实例目录和源码目录：换成各自的记号，后面的相对部分照留（<实例目录>/state/x）。"""
    s = str(text or "")
    s = URL.sub(lambda _: _tr("scrub.url_ph", lang), s)
    s = NAMED.sub(r"\1" + MASK, s)
    s = AUTH.sub(r"\1" + MASK, s)
    for path, key in ((instance, "scrub.instance_ph"), (source, "scrub.source_ph"), (os.path.expanduser("~") or "", "scrub.home_ph")):
        if path: s = s.replace(path, _tr(key, lang))
    s = TILDE.sub(lambda _: _tr("scrub.home_ph", lang), s)
    s = PATH.sub(lambda _: _tr("scrub.path_ph", lang), s)
    s = FEISHU_ID.sub(lambda _: _tr("scrub.id_ph", lang), s)
    s = USER.sub(lambda _: _tr("scrub.user_ph", lang), s)
    return PRIVATE_KEY.sub(MASK, TOKEN.sub(MASK, s))
