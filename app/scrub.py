#!/usr/bin/env python3
"""议题草稿脱敏的兜底（约定 9）：私人路径和密钥类的串换成记号或打码。自动更新批 A、批 B 共用这一份。

Input:  一格文字；实例语言；要换成记号的目录（实例目录、源码目录，不给就不换）；家目录（不给就用现在的）。说明那一格本来只由写死的句子和结构化字段拼，这里只是兜底
Output: 换好的文字。网址、飞书的 ID、@用户名换成记号；实例目录、源码目录连同后面的段整段换成各自的记号；以家目录、/home/、/Users/、/root/、/tmp/、~ 开头的路径
        整段换成 <家目录>，不留后半段（第四轮审查：批 A 的草稿曾带出 <家目录>/.aws/credentials）；别的绝对路径整段换成 <路径>。路径带空格、冒号、括号的也整段吃掉；
        token= / key: / Authorization: 后面的值遮到行尾，单独的 Bearer / Basic 也是；单独出现的常见令牌（sk-…、ghp_…、github_pat_…、AKIA…、xox?-… 这些）和私钥块打码
Pos:    纯函数，只认形状：不读盘、不联网、不写文件。agent_updates 的议题草稿调它。
        认不出的一律不归它管：没有固定形状的原文（聊天内容、主人名字、任务内容）本来就不进草稿，不靠这里挡
"""
import importlib.util, os, re, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
MASK = "***"
SEG = r"[\w.\-~@+%]+"   # 路径的一段
GAP = r"[ \t():]"       # 一条路径里段和段之间可能夹着的：空格、冒号、括号（换行不算：两行里的两条路径不并成一条）
EDGE = r"(?![\w.\-~@+%])"   # 一条路径到这里为止：后面还接着路径里的字符的不算完
# 路径头之后的段：中间夹着空格、冒号、括号、再接上一个词和下一段的（/srv/private dir/x、/srv/paren(dir)/x）算同一条路径，整段吃掉
TAIL = r"(?:(?:" + GAP + r"+[\w.\-~@+%]*" + GAP + r"*)?/" + SEG + r")*/?"
# 绝对路径：从 / 起一段或几段（这里的 \w 是故意的：斜杠两边都是普通中文时，如“主人/同事/主控”，不能当成路径）
PATH = re.compile(r"(?<![\w<>.\-])/" + SEG + TAIL)
# 家目录、实例目录、~ 开头的路径：边界和路径段只看英文字母数字下划线，汉字算边界外
# （\b、\w 把汉字也算单词字符，“负责人是/home/x已处理”认不出，后面跟汉字时还会把汉字一起吞掉）；
# 路径中间的中文用户名（后面还接着 /）照旧算在路径里，末尾不跟 / 的中文留给后面的正文
_W = r"A-Za-z0-9_.\-~@+%"
_CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
SEG_HOME = r"(?:" + "[" + _W + r"]+|[" + _CJK + r"]+(?=/))"
EDGE_HOME = r"(?![A-Za-z0-9_.\-~@+%])"
TAIL_HOME = r"(?:(?:" + GAP + r"+[A-Za-z0-9_.\-~@+%]*" + GAP + r"*)?/" + SEG_HOME + r")*/?"
HEAD_HOME = r"(?<![A-Za-z0-9_<>.\-])"
URL = re.compile(r"https?://\S+")
TILDE = re.compile(HEAD_HOME + r"~(?=/)" + TAIL_HOME)   # 以 ~ 开头的路径：连后面的段一起
HOME_HEADS = ("/home", "/Users", "/root", "/tmp")   # 家目录和这几个目录下的一律当私人的：从目录头起整段换成家目录的记号
FEISHU_ID = re.compile(r"(?<![A-Za-z0-9_])(?:ou|oc|om|on)_[A-Za-z0-9_]{4,}")
USER = re.compile(r"(?<![A-Za-z0-9_@])@[A-Za-z0-9_.\-]{2,}")
# token=…、key: …、"api_key": "…"、Authorization: …：名字后面到行尾整段遮掉；
# Python 异常类名（KeyError、SecretException 这类 XxxError/XxxException）是异常名，不是键名，后面的值不当成密钥整段遮掉
NAMED = re.compile(r"((?P<name>(?:token|key|secret|passw(?:or)?d|authorization)[\w-]*)[\"']?\s*[=:]\s*)(?P<rest>[^\n]*)", re.I)
AUTH = re.compile(r"((?<![A-Za-z0-9_])(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+", re.I)
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)")
# 单独出现的常见令牌：认前缀加足够长的主体
TOKEN = re.compile("|".join((
    r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_\-]{6,}",                                # OpenAI、Anthropic 风格
    r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})",  # GitHub
    r"(?<![A-Za-z0-9_])A[SKB]IA[0-9A-Z]{16}(?![A-Za-z0-9_])",                    # AWS 的访问密钥 ID
    r"(?<![A-Za-z0-9_])xox[abposr]-[0-9]{8,}-[A-Za-z0-9-]{8,}",                  # Slack
    r"(?<![A-Za-z0-9_])AIza[0-9A-Za-z_\-]{30,}",                                 # Google 的 API key
    r"(?<![A-Za-z0-9_])eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}",  # JWT
)))

_i18n = None
_PRIV = {}   # 家目录 -> 编译好的“家目录、/home、/Users、/root、/tmp 开头的路径”（每次调的时候按当时的家目录取，不在导入时定死）


def _tr(key, lang):
    """记号的写法从词表取（跟着实例语言）。词表读不了也不静默：照样抛错。"""
    global _i18n
    if _i18n is None:
        p = os.path.join(ROOT, "i18n.py"); st = os.stat(p); k = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))   # 和 tasks、agents… 同一个键：同一份词表在同一实例里只执行一次
        m = sys.modules.get(k)
        if m is None:
            spec = importlib.util.spec_from_file_location(k, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[k] = m
        _i18n = m
    return _i18n.tr(lang, key)


def _private_re(home):
    heads = tuple(sorted({h for h in HOME_HEADS + ((home or os.path.expanduser("~") or ""),) if h}, key=len, reverse=True))
    if heads not in _PRIV:
        _PRIV[heads] = re.compile(HEAD_HOME + r"(?:" + "|".join(re.escape(h) for h in heads) + r")" + EDGE_HOME + TAIL_HOME)
    return _PRIV[heads]


def _named_sub(text):
    """NAMED 的替换：异常类名后面不遮（真令牌留给 TOKEN 打码），其余照旧遮到行尾。"""
    def repl(m):
        name = m.group("name")
        if name[:1].isupper() and name.endswith(("Error", "Exception")):
            return m.group(1) + _named_sub(m.group("rest"))   # 同一行后面还有 token=… 的照遮
        return m.group(1) + MASK
    return NAMED.sub(repl, text)


def scrub(text, lang="zh", instance=None, source=None, home=None):
    """一格文字换好记号、打好码再返回。instance、source 是实例目录和源码目录：连同后面的段整段换成各自的记号，不留后半段（以前只换前缀，
    <实例目录>/state/x 的后半段照留）。home 是家目录，不给就用现在的：以它和 HOME_HEADS 开头的路径整段换成家目录的记号。
    顺序是实例目录、源码目录先换（它们在家目录、临时目录下面的也换成自己的记号，比“家目录”说得清），再换其余以家目录开头的。"""
    s = str(text or "")
    s = URL.sub(lambda _: _tr("scrub.url_ph", lang), s)
    s = _named_sub(s)
    s = AUTH.sub(r"\1" + MASK, s)
    for path, key in ((instance, "scrub.instance_ph"), (source, "scrub.source_ph")):
        if path: s = re.sub(re.escape(str(path)) + EDGE_HOME + TAIL_HOME, lambda _, key=key: _tr(key, lang), s)
    s = _private_re(home).sub(lambda _: _tr("scrub.home_ph", lang), s)
    s = TILDE.sub(lambda _: _tr("scrub.home_ph", lang), s)
    s = PATH.sub(lambda _: _tr("scrub.path_ph", lang), s)
    s = FEISHU_ID.sub(lambda _: _tr("scrub.id_ph", lang), s)
    s = USER.sub(lambda _: _tr("scrub.user_ph", lang), s)
    return PRIVATE_KEY.sub(MASK, TOKEN.sub(MASK, s))
