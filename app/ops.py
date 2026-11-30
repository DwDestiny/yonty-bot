#!/usr/bin/env python3
"""操作表：智能体请服务办事的命令（tasks.py <操作>）一律在这里登记。字段、谁能调、帮助文字和提示词里的用法都从这张表出，不另手写。

Input:  tasks.py 的命令行参数、bridge 套接字和定时运行发件箱收到的请求（dict）
Output: OPS 表；check() 校验请求、返回错误文字；usage()、help_text() 给提示词和 tasks.py help；receipt() 是命令输出的 JSON 回执
Pos:    tasks.py、bridge.py 按文件路径加载。方案见 docs/plan-protocol.md；这一版登记任务的交回、提问、进展，聊天的不回话
"""
import json

VERDICTS = ("done", "blocked", "failed")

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
