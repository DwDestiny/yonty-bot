#!/usr/bin/env python3
"""操作表：智能体请服务办事的命令（tasks.py <操作>）一律在这里登记。字段、谁能调、帮助文字和提示词里的用法都从这张表出，不另手写。

Input:  tasks.py 的命令行参数、bridge 套接字和定时运行发件箱收到的请求（dict）
Output: OPS 表；check() 校验请求、返回错误文字；usage()、help_text() 给提示词和 tasks.py help；receipt() 是命令输出的 JSON 回执
Pos:    tasks.py、bridge.py 按文件路径加载。方案见 docs/plan-protocol.md；登记了任务的交回、提问、进展，聊天的不回话、转交、任务指令、管任务去留、撤方案、停工复工和 batch（BOX 里的交进这一轮收件格）
"""
import json

VERDICTS = ("done", "blocked", "failed")
REASONS = ("做错", "没做全", "交回不实", "任务书漏", "评审必修", "CI没过", "环境", "需求变", "下一步")
CTL = ("处置", "改验证", "取消任务", "改依赖", "挂起")
BOX = ("instruct", "task", "drop-plan", "handoff", "stop", "resume")   # 聊天这几种会话交进这一轮收件格、收尾时执行的

# who：谁能调。task 是长任务（含定时运行），chat 是聊天、项目经理、投递、任务回报这几种会话的主代理
OPS = {
    "handback": {
        "who": ("task",), "stdin": "交回的总结（给派活人看：做了什么、怎么验的、分支和合并请求、还剩什么）",
        "args": {"verdict": {"choices": VERDICTS, "required": True, "help": "done 做成了；blocked 前置没满足、卡住了；failed 做不成"},
                 "evidence": {"list": True, "help": "证据：日志路径、提交号、合并请求链接，可写多个"}},
        "help": "这一轮的结局。做完、卡住、做不成都要交，一轮只算最后一次。交了以后写完回复结束这一轮。",
    },
    "ask": {
        "who": ("task",), "args": {"text": {"required": True, "help": "一句话问题，带上你的建议"}},
        "help": "要项目经理答的事（方案二选一、需求说不清）。交了就结束这一轮等回复。要主人授权、花钱、定方向的用 send 发给主人。",
    },
    "progress": {
        "who": ("task",), "args": {"text": {"required": True, "help": "一句话进展"}},
        "help": "进展汇报，马上转发到派活人所在的聊天。",
    },
    "instruct": {
        "who": ("chat",), "stdin": "给任务的话（照原样转进它的收件箱）",
        "args": {"task": {"required": True, "help": "短名#N"},
                 "reason": {"choices": REASONS, "help": "叫做完的任务接着干时写，是复盘的数据：做错、没做全、交回不实算没做好，其余不算"},
                 "release": {"help": "要负责人发版时写发到哪一步（比如 只发 beta）；不写就不是发版"}},
        "help": "给任务下指令（原来的 [任务指令]）。正文里不要单独起一行写“原因:”“发版:”，写成参数。",
    },
    "task": {
        "who": ("chat",),
        "args": {"do": {"choices": CTL, "required": True, "help": "处置：继续等 N｜重跑｜按失败收 理由｜没达成 理由；改验证：新命令；取消任务：原因；改依赖：标题、标题（没有写 无）；挂起：等什么"},
                 "task": {"required": True, "help": "短名#N"}, "arg": {"help": "动作后面的内容，一行"}, "why": {"help": "理由（改验证要写）"}},
        "help": "管任务的去留（原来的 [处置] [改验证] [取消任务] [改依赖] [挂起]）。",
    },
    "drop-plan": {
        "who": ("chat",), "args": {"name": {"required": True, "help": "方案名称"}, "why": {"required": True, "help": "为什么撤"},
                                   "project": {"help": "项目短名（主控写；项目经理不写）"}},
        "help": "撤掉整个方案（原来的 [撤方案]）。还有没完的任务会退回，先收掉。",
    },
    "handoff": {
        "who": ("chat",), "stdin": "你的理解、主人已定的事和边界（服务会带上主人的原话）",
        "args": {"project": {"required": True, "help": "项目短名；还没有任务的新仓库写路径"}},
        "help": "把这条消息交给项目的项目经理（原来的 [转交]）。",
    },
    "stop": {"who": ("chat",), "args": {"project": {"required": True, "help": "项目短名，或 全部"}}, "help": "停工（原来的 [停]），只有主人的话能停。"},
    "resume": {"who": ("chat",), "args": {"project": {"required": True, "help": "项目短名，或 全部"}}, "help": "复工（原来的 [继续]），只有主人亲口说的那一轮能复工。"},
    "batch": {
        "who": ("chat",), "stdin": "JSON 数组，每项是一条命令：{\"op\": \"instruct\", \"task\": \"短名#N\", \"text\": \"…\"}，字段跟单条命令的参数同名",
        "args": {}, "help": "一次交好几条命令。一条不对整批都不收。",
    },
    "quiet": {
        "who": ("chat",), "args": {},
        "help": "这一轮不用回话（任务回报、投递这类没人在等你说话的轮次）。跑了以后回复留空。人发来的消息要回话，不用它。",
    },
}


def usage(name, prog="python3 tasks.py"):
    """提示词里的一行用法。"""
    o = OPS[name]
    parts = [prog, name]
    for k, a in o["args"].items():
        v = "|".join(a["choices"]) if a.get("choices") else "…"
        s = f"--{k} {v}" if a.get("choices") else f'--{k} "{v}"'
        parts.append(s if a.get("required") else f"[{s}]" + (" …" if a.get("list") else ""))
    line = " ".join(parts)
    if o.get("stdin"): line += " <<'EOF'（下一行起写" + o["stdin"].split("（")[0] + "，最后一行写 EOF）"
    return line


def help_text(name=None, prog="python3 tasks.py"):
    if name and name not in OPS: return f"没有 {name} 这个操作。有：{'、'.join(OPS)}"
    out = []
    for n in ([name] if name else OPS):
        o = OPS[n]
        out.append(f"{usage(n, prog)}\n  {o['help']}")
        for k, a in o["args"].items(): out.append(f"  --{k}：{a['help']}" + ("（必填）" if a.get("required") else ""))
        if o.get("stdin"): out.append(f"  标准输入：{o['stdin']}")
    out.append("输出是一行 JSON 回执：ok 为 true 才算办成；没办成看 error 和 hint。")
    return "\n".join(out)


def check(name, req):
    """校验一条请求的字段。返回错误文字，没问题返回空串。"""
    o = OPS.get(name)
    if not o: return f"不认识的操作 {name}"
    for k, a in o["args"].items():
        v = req.get(k)
        if a.get("required") and (v is None or v == "" or v == []): return f"{name} 少了 --{k}"
        if v is not None and a.get("choices") and v not in a["choices"]: return f"--{k} 只能是 {'、'.join(a['choices'])}"
        if a.get("list") and v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)): return f"--{k} 要是一组文字"
        if not a.get("list") and v is not None and not isinstance(v, str): return f"--{k} 要是文字"
        if isinstance(v, str) and ("\n" in v or "\r" in v): return f"--{k} 只能写一行，多行的内容从标准输入交"
    extra = set(req) - set(o["args"]) - {"op", "text", "rid"}
    if extra: return f"{name} 不认识这些字段：{'、'.join(sorted(extra))}"
    return ""


def receipt(ok, op, msg="", hint="", **kw):
    """命令的回执：一行 JSON。"""
    r = {"ok": bool(ok), "op": op}
    r["msg" if ok else "error"] = msg
    if hint: r["hint"] = hint
    r.update(kw)
    return json.dumps(r, ensure_ascii=False)
