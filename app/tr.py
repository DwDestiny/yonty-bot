"""T 的唯一实现：人可见文案按中文原文取，中文实例逐字节原样，英文实例查 texts/en.json，查不到退回中文。

Input:  同目录 config.json 的 language（没写、读不了、写坏都当中文），同目录没有 config.json 时读环境变量 FCB_CONFIG 指的那份；英文时才读同目录 texts/en.json
Output: T(zh, *args)；i18n.T 和各模块里机器贴的 T/_T 助手都转调这里，一个事实一份
Pos:    app/tr.py，只用标准库。护栏钩子每次工具调用都起新进程，T 用不着 i18n.py（载一次约 60 毫秒）；中文实例只读一次 config.json，不读别的文件；
        参数只按位置占位 {0}{1}，没有参数不跑 format；本文件不放中文字面量（机器改写它会让 T 转调自己）。
"""
import json, os, re

_ROOT = os.path.dirname(os.path.abspath(__file__))
_LANG, _EN = [None], [None]   # 各读一次缓存；测试置回 None 重读

_PLURAL_S = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)((?:\s+[A-Za-z-]+)*?)\s+([A-Za-z]+)\(s\)")

def _plural_en(text):
    """英文实例的机器复数标记 task(s)：数字已经填好后按 1/非 1 展开，不把 (s) 露给人看。"""
    def one(m):
        word = m.group(3)
        if float(m.group(1)) == 1: out = word
        elif word.endswith("y") and (len(word) < 2 or word[-2].lower() not in "aeiou"): out = word[:-1] + "ies"
        elif word.endswith(("s", "x", "z", "ch", "sh")): out = word + "es"
        else: out = word + "s"
        return m.group(1) + m.group(2) + " " + out
    return _PLURAL_S.sub(one, text)


def _probe(p):
    """读一份 config.json 的 language，返回 (语言或 None, 原因)：文件不在、读不了、language 不是 zh/en 都把原因带回去。"""
    try:
        with open(p, encoding="utf-8") as f: cfg = json.loads(f.read())   # 钩子沙箱里 json.load 可能被打过补丁/坏掉：自己读文本再解，少依赖一层文件协议
    except (OSError, ValueError) as x: return None, "config.json unreadable: %s" % x
    return (cfg["language"], "") if isinstance(cfg, dict) and cfg.get("language") in ("zh", "en") else (None, "language missing or not zh/en")

def _lang():
    """实例语言，缺省中文：读同目录的 config.json；同目录没有（模块按真实路径从 releases/ 里加载）再读环境变量 FCB_CONFIG 指的那份；都不在、读不了、写坏都退回中文，T 自己不崩，配置损坏由钩子的失败关闭路径摆给用户。"""
    if _LANG[0] is None: _LANG[0] = _probe(os.path.join(_ROOT, "config.json"))[0] or (_probe(os.environ["FCB_CONFIG"])[0] if os.environ.get("FCB_CONFIG") else None) or "zh"
    return _LANG[0]

def _en():
    """texts/en.json：中文原文 -> 英文。文件不在按空表；在却读不了或不是对象是发布事故，当场报错不悄悄退。"""
    if _EN[0] is None:
        p = os.path.join(_ROOT, "texts", "en.json"); table = {}
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f: rows = json.loads(f.read())   # 同上
            if not isinstance(rows, dict): raise ValueError("texts/en.json top level must be an object")
            table = rows
        _EN[0] = table
    return _EN[0]

def T(zh, *args):
    if not isinstance(zh, str): raise TypeError("T: first argument must be str")
    out = _en().get(zh) if _lang() == "en" else None
    out = zh if not isinstance(out, str) or not out else out
    out = out.format(*args) if args else out
    return _plural_en(out) if _lang() == "en" else out
