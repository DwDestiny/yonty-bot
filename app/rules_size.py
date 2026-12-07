"""主控聊天系统提示的拼法和大小：准则 → 总览 → 守则 → 常驻提示词；超过 agy 的字节上限时说清守则各节多大。

Input:  准则、总览、守则的文本，常驻提示词 [(标题, 正文)]，上限和文件头的字节数
Output: 拼好的系统提示；按节的字节数；超限时给主人看的一段话（没超就是空串）
Pos:    tasks.py（拼系统提示、/status）和 scripts/scaffold.py（升级后提示）共用，只用标准库；agy 的上限常量在 agents.py
"""
import importlib.util, os

_exe = None   # 按名字找程序的入口，tasks.py 和 scaffold.py 加载后放进来（agents._exe / which_abs：PATH 只认绝对项，返回真实路径）；本模块只用标准库，自己不查 PATH


def _i18n():
    """同目录的 i18n.py 按路径加载：rules_size 也会被 scaffold 单独加载，不能假定 tasks 已经把它放进 sys.modules。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
    spec = importlib.util.spec_from_file_location("yb_rules_i18n_" + str(abs(hash(path))), path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def join_chat(charter, overview, rules, parts=()):
    """准则和总览放最前面：守则长，规则文件超过上限会截断后面的，截掉的该是主人自己加的那部分，不是准则。"""
    head = "".join(x.strip() + "\n\n" for x in (charter, overview) if x and x.strip())
    return head + rules.rstrip() + "".join(f"\n\n## {h}\n\n{b}" for h, b in parts) + "\n"


def sections(rules):
    """守则按 ## 标题分节：[(标题, 字节)]，第一个标题之前的叫“开头”。### 小节算在上一节里。"""
    out, cur, n = [], "开头", 0
    for line in rules.split("\n"):
        if line.startswith("## "):
            if n: out.append((cur, n))
            cur, n = line[3:].strip(), 0
        n += len(line.encode("utf-8")) + 1
    if n: out.append((cur, n))
    return out


def overrun(text, rules, limit, head=""):
    """text 是拼好的系统提示，rules 是其中的守则原文。head 是 Agent 自己加在前面的文件头。没超 limit 返回空串。"""
    total = len((head + text).encode("utf-8"))
    if total <= limit: return ""
    fixed = total - len(rules.encode("utf-8"))   # 准则、总览、文件头、常驻提示词：这里删不了
    big = "、".join(f"“{t}”{n} 字节" for t, n in sorted(sections(rules), key=lambda x: -x[1])[:6])
    back = ("把用不上的节精简或删掉（办法类的内容 tasks.py docs 主控 里有），或者 /model 主控 claude 换回 Claude。" if callable(_exe) and _exe("claude")
            else _i18n().tr("zh", "rules.overrun_suffix"))   # Claude 真在 PATH 的绝对项里才保留旧建议；没有就不指给人一条走不通的路
    return (f"主控的系统提示 {total} 字节，超过 agy 的 {limit} 字节上限（agy 按字节截断后面的，超了就不开工）。"
            f"准则、总览、常驻提示词和文件头共 {fixed} 字节，守则最大的几节：{big}。" + back)
