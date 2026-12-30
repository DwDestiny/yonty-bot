#!/usr/bin/env python3
"""操作表：智能体请服务办事的命令（tasks.py <操作>）一律在这里登记。字段、谁能调、帮助文字和提示词里的用法都从这张表出，不另手写。

Input:  tasks.py 的命令行参数、bridge 套接字和定时运行发件箱收到的请求（dict）
Output: OPS 表；check() 校验请求、返回错误文字；usage()、help_text() 给提示词和 tasks.py help；receipt() 是命令输出的 JSON 回执
Pos:    tasks.py 按文件路径加载；bridge.py 经 tasks.ops 用同一份。方案见 docs/archive/plan-protocol.md；任务的交回、提问、进展、交接、投递，聊天的全部办事命令（BOX 里的交进这一轮收件格，收尾时执行；diag 当场执行）
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, os, re

agent_names = lambda: ()


def agent_choices(): return tuple(agent_names())


def canon_choice(cs, v):
    """可选值输入归一：v 是某个中文可选值的英文别名（协议词表 task_do 等）时，返回对应的中文存盘词；不是返回 None。
    通用写法：把每个中文可选值当标识在协议词表里找它的英文别名，命中即归一；词表没收的不动。"""
    if not isinstance(v, str): return None
    mod = _i18n()   # 同目录 i18n.py 都装不上的话整个实例已经坏了，让它抛，不静默退回原文
    for ns in mod.ALIAS_NAMESPACES:
        ident = mod.canon(ns, v)
        if not ident: continue
        zh = mod.label(ns, ident, "zh")
        if zh in cs: return zh
    return None


_LANG = []


def lang():
    """实例语言：config.json 在 i18n.py 旁边，照它读；不在（单跑脚本的夹具）按中文。"""
    if not _LANG:
        mod = _i18n(); p = os.path.join(os.path.dirname(os.path.abspath(mod.__file__)), "config.json")
        _LANG.append(mod.language() if os.path.isfile(p) else "zh")
    return _LANG[0]


def shown(cs):
    """可选值给人看的写法（用法提示、命令行帮助）：英文实例里协议词表收了的词写英文（question、done……），其余原样；中文实例原样。"""
    return tuple(_i18n().word_en(c) for c in cs) if lang() == "en" else tuple(cs)


def choices(a):
    """参数定义里的可选值：可调用对象现取，tuple/list 原样用；空 tuple 表示没有可选值表。"""
    c = a.get("choices")
    return tuple(c() if callable(c) else c or ())


KEY_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_I18N = None


def _i18n():
    """同目录 i18n.py 按路径加载；直连 ops 的兜底，实例里优先用 tasks 注入的 translate。词表按真实文件身份、文件状态和模块所在的真实目录共享。"""
    global _I18N
    if _I18N is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
        st = os.stat(path)
        key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _I18N = m
    return _I18N


def text(key, **kw):
    fn = globals().get("translate")
    if callable(fn): return fn(key, **kw)
    m = _i18n()
    try: lang = m.language()
    except OSError: lang = "zh"
    return m.tr(lang, key, **kw)


def help_text_of(v):
    return text(str(v)[5:]) if str(v).startswith("i18n:") else str(v)


def key_error(v):
    """稳定键（--key）不合规时的错误文字；合规返回空串。"""
    return "" if v and KEY_RE.fullmatch(str(v)) else text("key.bad")


VERDICTS = ("done", "blocked", "failed")
def _reasons():
    """返工原因的选项跟复盘用同一份分类（retro.causes，#69）：在同一个目录的 retro.py 里。"""
    import importlib.util, os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "retro.py")
    try:
        s = importlib.util.spec_from_file_location("_retro_for_ops", p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
        return tuple(m.CAUSES)
    except Exception:
        return ("做错", "没做全", "交回不实", "任务书漏", "评审必修", "CI没过", "环境", "需求变", "下一步")

REASONS = _reasons()


def _otr(key):
    """操作表文字也走 i18n：ops 按文件路径加载，实例语言从旁边的 config.json 现取；仓库里没有实例配置时用中文。
    i18n 模块经 _i18n() 按模块缓存；语言不按模块缓存，逐 key 现取，实例换语言后新加载的 ops 不受影响。"""
    m = _i18n()
    try: lang = m.language()
    except Exception: lang = "zh"
    return m.tr(lang, key)
def _do(key):
    """task --do 的协议词固定取中文写法：命令里写的就是它，不跟实例语言变。"""
    return _i18n().tr("zh", key)


CTL = ("处置", "改验证", "取消任务", "改依赖", "挂起", "恢复", "换模型", "close", _do("tree.do.redo"), _do("tree.do.reassign"))
EFFORTS = ("low", "medium", "high", "xhigh", "max")
CATS = ("授权", "花钱", "方向", "动作", "进展", "节点", "完成", "问题", "留言")   # 跟 delivery.CATS 一致，测试核对；机器可选值固定中文，给人看的写法在 shown() 按语言译
BOX = ("instruct", "task", "drop-plan", "handoff", "stop", "resume", "plan", "dispatch", "schedule", "board", "handover",
       "send")   # cleanup、diag 当场办，不进收件格   # 聊天这几种会话交进这一轮收件格、收尾时执行的
NOW = ("diag", "cleanup", "sched", "watch", "persona", "member", "line", "trigger", "hook", "project", "skillhub", "attach", "need", "tree", "secret", "merge")   # 当场办的：经身份套接字交，服务办完把结果回给这一轮
MEMBER_ONLY = ("plan", "board", "handover")   # 聊天里不能交：方案、看板、交接是项目主负责人（和名下有线的成员）在自己的任务里用的，当场办

# who：谁能调。task 是长任务（含定时运行），chat 是聊天、投递、任务回报这几种会话的主代理
OPS = {
    "handback": {
        "who": ("task",), "stdin": T('交回的总结（给派活人看：做了什么、怎么验的、分支和合并请求、还剩什么）'),
        "args": {"verdict": {"choices": VERDICTS, "required": True, "help": T('done 做成了；blocked 前置没满足、卡住了；failed 做不成')},
                 "evidence": {"list": True, "help": T('证据：日志路径、提交号、合并请求链接，可写多个')}},
        "help": T('这一轮的结局。做完、卡住、做不成都要交，一轮只算最后一次。交了以后写完回复结束这一轮。'),
    },
    "ask": {
        "who": ("task",), "args": {"text": {"required": True, "help": T('一句话问题，带上你的建议')}},
        "help": T('要上级答的事（方案二选一、需求说不清）。交了就结束这一轮等回复。要主人授权、花钱、定方向的用 send 发给主人。'),
    },
    "progress": {
        "who": ("task",), "args": {"text": {"required": True, "help": T('一句话进展')}},
        "help": T('进展汇报，马上转发到派活人所在的聊天。'),
    },
    "instruct": {
        "who": ("chat", "task"), "stdin": T('给任务的话（照原样转进它的收件箱）'),
        "args": {"task": {"required": True, "help": T('短名#N')},
                 "reason": {"choices": REASONS, "help": T('叫做完的任务接着干时写，是复盘的数据，从这几类里选：') + ("、" if lang() == "zh" else ", ").join(shown(REASONS))},   # 存盘词固定中文，帮助里摆的按实例语言
                 "release": {"help": T('要负责人发版时写发到哪一步（比如 只发 beta）；不写就不是发版')},
                 "budget": {"help": T('把这个任务的预算加到多少美元（只有主人说过、或你有权定的时候写）')},
                 "unlock-accept": {"flag": True, "help": T('放开独立验收测试（验收测试确实写错了，主人或上级点过头）')}},
        "help": "i18n:ops.instruct.help",
    },
    "task": {
        "who": ("chat", "task"),
        "args": {"do": {"choices": CTL, "required": True, "help": "i18n:ops.task.do"},
                 "task": {"required": True, "help": T('短名#N')}, "arg": {"help": T('动作后面的内容，一行')}, "why": {"help": T('理由（改验证要写）')}},
        "help": "i18n:ops.task.help",
    },
    "drop-plan": {
        "who": ("chat",), "args": {"name": {"required": True, "help": T('方案名称')}, "why": {"required": True, "help": T('为什么撤')},
                                   "project": {"help": T('项目短名（主控写）')}},
        "help": T('撤掉整个方案（原来的 [撤方案]）。还有没完的任务会退回，先收掉。'),
    },
    "handoff": {
        "who": ("chat",), "stdin": T('可选的协调留言，不超过 300 字，补背景用，不转述主人的话（服务自己带主人的原话）'),
        "args": {"to": {"help": T('成员名')}, "project": {"help": T('项目短名，等于交给它的主负责人；新仓库写路径')},
                 "title": {"help": _otr("ops.arg.goal_title")}, "need": {"help": _otr("ops.arg.need_root")},
                 "not-name": {"flag": True, "help": _otr("ops.arg.not_name")},
                 "of": {"help": _otr("ops.arg.handoff_of")}},
        "help": T('把主人这条消息原样交给成员（--to 成员名，或 --project 项目）。'),
    },
    "chatlog": {"who": ("task",), "args": {"limit": {"help": _otr("ops.arg.chatlog_limit")}}, "help": _otr("ops.chatlog.help")},
    "stop": {"who": ("chat",), "args": {"task": {"required": True, "help": T('短名#N')}}, "help": T('停一个任务（原来的 [停]），只有主人的话能停。')},
    "resume": {"who": ("chat",), "args": {"task": {"required": True, "help": T('短名#N')}}, "help": T('让停住的一个任务复工（原来的 [继续]），只有主人亲口说的那一轮能复工。')},
    "plan": {
        "who": ("chat", "task"), "stdin": T('方案正文：定性（做什么、给谁、做到什么程度）和任务单。任务单写一行“任务:”，下面一行一个任务：- 标题 | 文件 | 依赖 | 第四栏（只有另开的写）'),
        "args": {"name": {"required": True, "help": T('方案名称；重发同名的就是往里补，任务单列全了就整份换新')},
                 "version": {"help": T('版本号 x.y.z（没有版本号写 日期-主题；一个任务就做完的小活写 临时）')},
                 "another": {"help": T('真要另开一个版本、补发旧版本或一天超过 3 个临时活时写理由')},
                 "budget": {"help": T('整个方案的预算，美元数字')},
                 "remove": {"help": T('不做了的任务标题，用顿号分开（已经派出去的去不掉，用 task --do 取消任务）')}},
        "help": T('登记或更新方案（原来的 [方案]）。版本、另开、预算、去掉写成参数，正文里不要再单独起一行写。'),
    },
    "dispatch": {
        "who": ("chat", "task"), "stdin": T('任务书（已核实、边界、验收这些写实）'),
        "args": {"title": {"required": True, "help": T('任务标题；方案里的任务要跟任务单一字不差')},
                 "repo": {"help": T('仓库路径')}, "plan": {"help": T('方案名称（派方案里的任务时写）')},
                 "role": {"help": T('角色：开发、排查、评审、产品、需求、验收、杂活')},
                 "files": {"help": T('它独占改的文件或目录，用逗号分开')}, "deps": {"help": T('要等的任务标题，用顿号分开')},
                 "verify": {"help": T('判断做没做成的命令；实在没有写 无')},
                 "model": {"help": T('haiku、sonnet、opus；不写由服务定')}, "forced": {"flag": True, "help": T('模型是主人指定的')},
                 "effort": {"choices": EFFORTS, "help": T('思考档')}, "agent": {"choices": agent_choices, "help": T('智能体，不写用 claude')},
                 "target": {"help": T('合并目标分支（合并请求指向它），不写用仓库默认分支')},
                 "base": {"help": T('开工基准分支：从它切出任务分支（比如另一个任务还没合并的分支），不写跟目标分支一样')}, "mem": {"help": T('资源估计，比如 4G 编译')},
                 "budget": {"help": T('检查点，美元数字，后面可跟估计的理由')},
                 "need": {"help": "i18n:ops.arg.need_root"},
                 "line": {"help": T('挂在哪条线（tasks.py line --do list 看）：交给这条线的负责成员，接着它的会话和档案干。一次就完的小活不写，服务建临时成员')},
                 "member": {"help": T('交给这个成员（它的项目里的成员）：接着它的会话和档案干。不写 --line 也不写 --member 的小活，服务建一个临时成员，做完自动退场')},
                 "need": {"help": _otr("ops.arg.need_root")},
                 "thing": {"help": T('老写法（4.0 起改用 --line）：名字正好是一条线就交给那条线；不是线的照老规矩归事，回执提示改用 --line')},
                 "craft": {"help": T('画面活写参照和要的效果，从 opus 起步')}, "now": {"flag": True, "help": T('不等内存余量，立即放行（只守底线）')},
                 "cloud": {"flag": True, "help": T('在云端执行')}, "accept": {"flag": True, "help": T('独立验收：先由验收角色写测试，负责人不能改')},
                 "draft": {"flag": True, "help": T('只看方向：交一版给人挑，不算做完')}, "closing": {"flag": True, "help": T('收口任务（老方案用）')},
                 "review-again": {"flag": True, "help": T('评审轮数到上限后主人同意再审一轮')},
                 "not-name": {"flag": True, "help": _otr("ops.arg.not_name")}},
        "help": T('派一个后台任务（原来的 [派活]）。一个任务一条命令；几个一起派用 batch。成员的任务里用：只派给自己或下级；这条链的发起人不是主人时先请主人批，主人发起的照旧免批；不能上云端、不带发版；不写 --line 也不写 --member 的小活，服务建一个挂在你名下的临时成员；项目没有闸门（project --workflow 和 team.workflow 都没设，或项目写 无）时不用先有方案。'),
    },
    "schedule": {
        "who": ("chat",), "stdin": T('任务书：每次运行要做什么、什么情况下发给谁'),
        "args": {"repo": {"required": True, "help": T('仓库路径')},
                 "when": {"required": True, "help": T('时间表：每 30 分钟｜cron 0 9 * * *｜一次 2026-12-01 09:00｜自定 最短 10 分钟 最长 1 天')},
                 "name": {"help": T('名字')}, "title": {"help": T('每次运行的任务标题')}, "role": {"help": T('角色')},
                 "model": {"help": T('模型')}, "effort": {"choices": EFFORTS, "help": T('思考档')}, "verify": {"help": T('验证命令')},
                 "probe": {"help": T('探针命令：先跑它，输出没变就跳过这次')}, "probe-every": {"help": T('探针多久跑一次，比如 2 分钟')},
                 "to": {"help": T('结果发给谁，默认主控')}, "read": {"help": _otr("ops.schedule.arg.read")},
                 "tools": {"help": T('范围-工具，默认 Read Grep Glob')}, "mcp": {"help": T('范围-MCP')},
                 "devices": {"help": T('范围-设备（只有主人私聊能给）')}, "actions": {"help": T('范围-动作')},
                 "replace": {"help": T('改已有的定时任务：写它的编号 短名#SN，内容整份换成这次交的（编号不变）')}},
        "help": T('建定时任务（原来的 [定时]）。同一个项目里名字不能重：要改已有的，加 --replace 短名#SN 整份重交，别另建一个。'),
    },
    "sched": {
        "who": ("chat",), "now": True,
        "args": {"do": {"choices": ("list", "pause", "resume", "stop", "approve"), "required": True,
                        "help": T('list 列出清单（编号、时间表、状态、运行安排、连续失败、验证）；pause 暂停；resume 恢复（失败计数清零）；stop 停用（之后不会再运行；历史还在）；approve 批准（探针改过、新建待批的）')},
                 "ref": {"help": T('短名#SN（list 不用写）')}, "why": {"help": T('为什么')}},
        "help": T('看和开关定时任务，当场办，结果在回执里。主人私聊这条链上的主控能动这个聊天建的定时任务；同事建的只有主人能批。'),
    },
    "persona": {
        "who": ("chat",), "now": True, "stdin": T('常驻提示词全文（空的就是删掉）'),
        "args": {"target": {"required": True, "help": T('给谁：角色 名字｜项目 短名')}},
        "help": T('写主人定的常驻提示词（人设、长期要求）：服务开会话时自动带上，不靠智能体自己去读。只在主人私聊里由主控交，服务来写；智能体改不了这些文件。'),
    },
    "watch": {
        "who": ("chat",), "now": True,
        "args": {"do": {"choices": ("add", "stop", "list"), "required": True, "help": T('add 挂一个盯着的工作；stop 停掉；list 列出')},
                 "task": {"help": T('add：接这件工作的任务 短名#N；stop：短名#W编号')},
                 "source": {"help": T('外部来源的名字（config.json 的 webhook.sources 里的）')},
                 "match": {"help": T('正文里含这几个字才算（不写就是这个来源来的都算）')},
                 "note": {"help": T('一句话：来了以后要它做什么')}},
        "help": T('盯着的工作：外部推送（GitHub、X、转发器）来了，服务验过签名，交给接这件工作的任务接着办，权限照它原来的。只在主人私聊里由主控挂。'),
    },
    "hook": {
        "who": ("chat",), "now": True,
        "args": {"do": {"choices": ("list", "add", "remove"), "required": True,
                        "help": T('list 看有哪些来源、监听在不在；add 接一个外部事件来源；remove 撤掉服务管的来源')},
                 "name": {"help": T('来源名：字母、数字、短横线，就是地址里 /hook/ 后面那一段')},
                 "kind": {"choices": ("hmac", "github", "x"), "help": T('验法，不写是 hmac')},
                 "rate": {"help": T('每分钟最多收几次，不写是 60')},
                 "secret-file": {"help": T('add：密钥文件的绝对路径（你生成、同时填给对方的那一串；x 是 X 应用的 API Secret）')},
                 "why": {"help": T('做什么用（主人看这个决定）')}},
        "help": T('外部事件来源：add 发改配置的权限请求，主人允许了服务写配置、存密钥、当场开始收，不用重启；remove 当场办。公网地址（隧道、转发器）由项目自己搭，指到本机监听。只在主人私聊里由主控用。'),
    },
    "member": {
        "who": ("chat", "task"), "now": True,
        "args": {"do": {"choices": ("add", "set", "retire", "list", "show", "templates"), "required": True,
                        "help": T('add 建成员（要写 --intro 和 --objective）；set 改它的介绍、目标、设定、头衔、上级、Agent、模型、思考档、会话、权限、token；retire 退场（档案留着，触发器停掉；主负责人先换人）；list 列出；show 看一个；templates 看模板')},
                 "name": {"help": T('成员的名字：1–12 个字，只用文字、数字和 . _ -，全实例唯一，例 Max；add 不写就从内置名字表里取一个，回执里写明。别的命令里 --name、--member 都写名字（/members 里显示的那个）')}, "template": {"choices": ("探查", "执行", "评审", "调研"), "help": T('模板，不写用 执行')},
                 "repo": {"help": T('add：成员所在项目的仓库路径')}, "agent": {"choices": agent_choices, "help": T('Agent（harness），不写用 claude')},
                 "model": {"help": T('模型')}, "effort": {"choices": EFFORTS, "help": T('思考档')},
                 "line": {"help": T('add：顺手开一条线让它负责')}, "kind": {"choices": ("版本", "常驻"), "help": T('线的类型，不写是 常驻')}, "goal": {"help": T('线的目标，一句话（成员自己的行为目标是 --objective）')},
                 "intro": {"help": T('一句话介绍：它是谁、管什么（add 必填；旧参数 --about 同义）')},
                 "objective": {"help": T('行为目标，一句话：它要做成什么、什么算做好（add 必填）')},
                 "persona": {"help": T('设定：说话和做事的风格，可不写')}, "title": {"help": T('头衔，显示用，可不写')},
                 "parent": {"help": T('上级：主人，或本项目在岗成员的名字。不写：项目有主负责人就是它，没有就是主人')},
                 "session": {"choices": ("接着", "新开"), "help": T('接着：一直用同一段会话；新开：每次一个新会话')},
                 "read": {"help": _otr("ops.member.arg.read")}, "tools": {"help": T('权限-工具，空格分开，不写按模板')},
                 "mcp": {"help": T('权限-MCP（要主人批）')}, "devices": {"help": T('权限-设备（要主人批）')}, "actions": {"help": T('权限-动作（要主人批）')},
                 "to": {"help": T('触发器跑的结果默认发给谁，不写是 主控')},
                 "token": {"help": T('token 设置，键=值 空格分开：warm_min max_ctx cold_ctx compact_window cache_ttl warm_compact')},
                 "why": {"help": T('要项目外权限的理由（主人看着这一句批）')}, "about": {"help": T('旧参数，同 --intro')},
                 "cloud": {"choices": ("on", "off"), "help": T('Devin 成员的云端会话（默认关，只由主人这条链设）：on 让它的任务上云端；只有主人在 tasks.agents.devin.cloud.repos 列了的 GitHub 仓库才上，别的照旧本机跑；按套餐额度计')},
                 "cloud-platform": {"choices": ("linux", "macos", "windows"), "help": T('云端机器的平台，不写 linux')}, "cloud-version": {"help": T('云端的智能体档（devin_version），要在配置允许的名单里；极速和免费档不行')},
                 "cloud-repos": {"help": T('能上云的仓库，GitHub 的 owner/name 逗号分隔；只能比配置里主人列的更窄')}, "cloud-gpu": {"choices": ("on", "off"), "help": T('云端任务要显卡：让它先申请 T4，要主人在 Devin 网页里点同意')},
                 "feishu-app": {"help": _otr("ops.member.feishu_app")}},
        "help": T('成员：有名字的智能体，有名字、头衔、介绍、设定和行为目标，记它用哪个 Agent、模型、思考档、负责哪条线、权限和 token 设置。默认权限只到它的项目；超出项目的发给主人批，已获批的上级给下级同等或更小的不用再批。主人私聊这条链上的主控能改；项目主负责人和名下有线的成员在任务里能建下级（上级自动是自己，工具不超过自己的，最多 5 层、每人 8 个下级、全实例 40 个），只能改自己的下级。名字是给人叫的：主人的话以“名字：”开头直达它，handoff、dispatch、trigger 里的 --to、--member 都写名字；名字只有主人能改（/member rename），改了以后档案、任务、触发器、已批权限都跟着走，命令里要用新名字。'),
    },
    "line": {
        "who": ("chat", "task"), "now": True,
        "args": {"do": {"choices": ("open", "close", "assign", "list"), "required": True, "help": T('open 开线；close 收线（负责的成员跟着退场，主负责人不退）；assign 把线交给另一个成员；list 列出')},
                 "name": {"help": T('线的名字')}, "kind": {"choices": ("版本", "常驻"), "help": T('版本：有做完的一天；常驻：一直做。不写是 常驻')},
                 "member": {"help": T('负责的成员（一个成员只管一条线，项目主负责人例外）')}, "repo": {"help": T('仓库路径（写了 --member 可以不写）')},
                 "goal": {"help": T('线的目标，一句话')}, "why": {"help": T('收线的理由')}},
        "help": T('线：一个负责人从头做到尾的一条工作。版本有结束的一天，常驻线没有。派活写 --line 交给这条线的成员。成员的任务里（项目主负责人、名下有线的成员）也能开线，只能交给自己或自己的下级。'),
    },
    "trigger": {
        "who": ("chat", "task"), "now": True, "stdin": T('每次来了要成员做什么（定时必填；外部事件可以不写）'),
        "args": {"do": {"choices": ("add", "stop", "list"), "required": True, "help": T('add 挂一个；stop 停掉；list 列出')},
                 "member": {"help": T('挂给哪个成员')}, "when": {"help": T('定时：每 30 分钟｜cron 0 9 * * *｜一次 2026-12-01 09:00｜自定 最短 10 分钟 最长 1 天')},
                 "source": {"help": T('外部事件：来源名（config.json 的 webhook.sources 里的）')}, "match": {"help": T('外部事件：正文含这几个字才算')},
                 "session": {"choices": ("接着", "新开"), "help": T('接着：进成员的长期会话；新开：每次一个新会话（比如每天一份汇报）')},
                 "name": {"help": T('定时：名字')}, "title": {"help": T('定时：每次运行的任务标题')}, "to": {"help": T('结果发给谁，不写用成员的')},
                 "verify": {"help": T('定时：验证命令')}, "probe": {"help": T('定时：探针命令，输出没变就跳过')}, "probe-every": {"help": T('探针多久跑一次')},
                 "key": {"help": "i18n:key.help"},
                 "ref": {"help": T('stop：编号 短名#SN 或 短名#WN')}},
        "out": {"ref": "i18n:ops.out.ref.trigger", "changed": "i18n:ops.out.changed.trigger", "status": "i18n:ops.out.status.trigger"},
        "help": T('触发器：定时任务、外部事件挂在成员身上。来了按成员的身份和权限跑一次，触发器自己不带权限；老实例的协调成员身上的触发器升级时改挂项目主负责人。成员的任务里（项目主负责人、名下有线的成员）也能挂，只挂给自己或自己的下级，结果只能发给自己或上级。'),
    },
    "project": {
        "who": ("chat", "task"), "now": True,
        "args": {"do": {"choices": ("list", "set", "show", "merge", "move-repo", "withdraw", "split"), "required": True, "help": T('list 列出项目和它们的主负责人；show 看一个项目；set 指定主负责人；merge 合并项目；move-repo 挪仓库；withdraw 撤项目；split 把合进来的仓库和短名拆回去')},
                 "project": {"help": T('项目短名；还没有任务的新仓库写路径')}, "member": {"help": T('set：做主负责人的成员（在岗，是这个项目的）')},
                 "source": {"list": True, "help": "i18n:ops.project.source"}, "repo": {"help": "i18n:ops.project.repo"}, "confirm": {"flag": True, "help": "i18n:ops.project.confirm"},
                 "workflow": {"help": T('set：这个项目的派活闸门（方案、版本、任务书检查）。写 内置 用内置工作流，写路径用自己的工作流；写 无 是不要闸门，写 默认 回到实例缺省，不写不变')},
                 "accept-agent": {"help": "i18n:ops.project.accept_agent"}},
        "help": T('项目的主负责人和开关：每个项目有一个主负责人，没有就不开工。主负责人管整个项目：开线、派活、带下级。换人时，原来挂在旧负责人下的成员一并转到新负责人下。set、merge、move-repo、withdraw、split 只在主人私聊这条链上用；成员的任务里只能 list、show。merge/move-repo/withdraw/split 不带 --confirm 只预演，带了才执行。'),
    },
    "skillhub": {
        "who": ("chat", "task"), "now": True,
        "args": {"do": {"choices": ("register", "list", "mount", "unmount", "delete"), "required": True, "help": _otr("ops.skillhub.do")},
                 "name": {"help": _otr("ops.skillhub.name")}, "from": {"help": _otr("ops.skillhub.from")},
                 "project": {"help": _otr("ops.skillhub.project")}, "replace": {"flag": True, "help": _otr("ops.skillhub.replace")}},
        "help": _otr("ops.skillhub.help"),
    },
    "history": {
        "who": ("task",),
        "args": {"task": {"help": _otr("ops.history.task")}, "last": {"help": _otr("ops.history.last")}},
        "help": _otr("ops.history.help"),
    },
    "docs": {
        "who": ("chat", "task"), "now": True, "args": {"topic": {"help": T('主题或命令名；不写列出全部')}},
        "help": T('读 Yonty Bot 的产品说明：分主题的文档，或一条命令的参数和谁能调。派活、建成员、挂触发器前拿不准就先读。'),
    },
    "board": {"who": ("chat", "task"), "args": {"text": {"required": True, "help": T('一句话：这个项目现在的状况')}}, "help": T('更新看板上这个项目的一句话（原来的 [看板]），项目主负责人在自己的任务里用。')},
    "handover": {
        "who": ("chat", "task"), "stdin": T('交接：按栏写 现状：、待办：、决定：、约定：、通知 某事：，其余算笔记'),
        "args": {}, "help": T('写交接（原来的 [交接]）。下次可能是看不到这段对话的新会话接手，它只看这份。'),
    },
    "send": {
        "who": ("chat", "task"), "stdin": T('要说的话'),
        "args": {"to": {"required": True, "help": T('目标：主人、派活人、聊天、主控、上级、成员 名字、短名#N、事 项目/事名、记录')},
                 "kind": {"required": True, "choices": CATS, "help": T('类别')}, "reply": {"choices": ("是", "否"), "help": T('要不要回复（不写按类别定）')}},
        "help": T('投递一条消息（原来的 [投递 目标 类别]）。任务、主控交的当场送，投给任务的按留言进收件箱（不叫醒它）。'),
    },
    "cleanup": {
        "who": ("chat",), "args": {"task": {"required": True, "help": T('短名#N')}},
        "help": T('删掉已合并任务的工作树和 bot/ 分支（本地和远端）。服务按任务记录删：主人派的、已完成或取消、分支已合进去、没有还要接着它干的任务才删。'),
    },
    "diag": {
        "who": ("chat",), "now": True,
        "args": {"task": {"help": _otr("ops.diag.task")}, "errors": {"flag": True, "help": _otr("ops.diag.errors")},
                 "days": {"help": _otr("ops.diag.days")}, "detail": {"help": _otr("ops.diag.detail")},
                 "versions": {"flag": True, "help": _otr("ops.diag.versions")}},
        "help": _otr("ops.diag.help"),
    },
    "fetch": {
        "who": ("task",),
        "args": {"repo": {"required": True, "help": "i18n:ops.fetch.arg.repo"},
                 "ref": {"help": "i18n:ops.fetch.arg.ref"}},
        "help": "i18n:ops.fetch.help",
    },
    "merge": {
        "who": ("chat", "task"), "now": True,
        "args": {"pr": {"required": True, "help": "i18n:ops.merge.arg.pr"},
                 "repo": {"help": "i18n:ops.merge.arg.repo"},
                 "method": {"choices": ("merge", "squash", "rebase"), "help": "i18n:ops.merge.arg.method"},
                 "delete-branch": {"flag": True, "help": "i18n:ops.merge.arg.delete_branch"},
                 "why": {"help": "i18n:ops.merge.arg.why"}},
        "out": {"pid": "i18n:ops.merge.out.pid", "status": "i18n:ops.merge.out.status", "url": "i18n:ops.merge.out.url"},
        "help": "i18n:ops.merge.help",
    },
    "secret": {
        "who": ("task",), "now": True,
        "args": {"do": {"choices": ("ask", "list"), "required": True, "help": "i18n:ops.secret.arg.do"},
                 "project": {"help": "i18n:ops.secret.arg.project"},
                 "name": {"help": "i18n:ops.secret.arg.name"},
                 "why": {"help": "i18n:ops.secret.arg.why"}},
        "help": "i18n:ops.secret.help",
    },
    "grant": {
        "who": ("chat", "task"), "now": True,
        "args": {"do": {"choices": ("read",), "help": _otr("ops.grant.arg.do")},
                 "id": {"help": _otr("ops.grant.arg.id")}, "file": {"help": _otr("ops.grant.arg.file")},
                 "offset": {"help": _otr("ops.grant.arg.offset")}, "limit": {"help": _otr("ops.grant.arg.limit")},
                 "grep": {"help": _otr("ops.grant.arg.grep")}, "since": {"help": _otr("ops.grant.arg.since")}, "view": {"help": _otr("ops.grant.arg.view")},
                 "read": {"help": _otr("ops.grant.arg.read")},
                 "why": {"help": _otr("ops.grant.arg.why")},
                 "ttl": {"help": _otr("ops.grant.arg.ttl")}},
        "help": _otr("ops.grant.help"),
    },
    "batch": {
        "who": ("chat",), "stdin": T('JSON 数组，每项是一条命令：{"op": "instruct", "task": "短名#N", "text": "…"}，字段跟单条命令的参数同名'),
        "args": {}, "help": T('一次交好几条命令。一条不对整批都不收。'),
    },
    "agents": {
        "who": ("chat", "task"), "now": True,
        "args": {"do": {"choices": ("list", "choose", "default"), "required": True, "help": _otr("ops.agents.do")},
                 "prefer": {"help": _otr("ops.agents.prefer")}, "fallback": {"help": _otr("ops.agents.fallback")},
                 "repo": {"help": _otr("ops.agents.repo")}, "model": {"help": _otr("ops.agents.model")},
                 "effort": {"help": _otr("ops.agents.effort")}, "purpose": {"help": _otr("ops.agents.purpose")}},
        "help": _otr("ops.agents.help"),
    },
    "attach": {
        "who": ("chat",), "now": True, "args": {"task": {"required": True, "help": _otr("ops.attach.task")}},
        "help": _otr("ops.attach.help"),
    },
    "need": {
        "who": ("chat", "task"), "now": True,
        "args": {"task": {"help": "i18n:ops.arg.need_root"}, "do": {"choices": ("brief", "close", "goal", "origin", "list-adds", "move", "void"), "help": "i18n:ops.need.help"},
                 "text": {"help": "i18n:ops.need.help"}, "idem": {"help": "i18n:ops.need.help"}, "entry": {"help": "i18n:ops.need.help"},
                 "n": {"help": "i18n:ops.arg.need_n"}, "to": {"help": "i18n:ops.arg.need_to"}},
        "help": _otr("ops.need.help"),
    },
    "tree": {
        "who": ("chat", "task"), "now": True,
        "args": {"task": {"help": "i18n:ops.arg.need_root"}},
        "help": _otr("ops.tree.help"),
    },
    "quiet": {
        "who": ("chat",), "args": {},
        "help": T('只用于兼容的非对话轮（任务回报、投递这类没人在等你说话的轮次）。真人发来的消息禁跑 quiet：跑完直接结束即可，不用留空。'),
    },
    "reply": {
        "who": ("chat", "task"), "stdin": T('要发给人的回复正文'), "args": {},
        "help": T('显式交出这一轮要发给人的最终回复正文（支持 --text 单行或标准输入多行）：主控聊天交给主人，成员任务交给上级。交了以后这一轮收尾按这条发，后续再吐出的文字不会覆盖或重复发。'),
    },
}


def usage(name, prog="python3 tasks.py"):
    """提示词里的一行用法。"""
    o = OPS[name]
    parts = [prog, name]
    for k, a in o["args"].items():
        cs = choices(a)
        v = "|".join(shown(cs)) if cs else "…"
        s = f"--{k}" if a.get("flag") else f"--{k} {v}" if cs else f'--{k} "{v}"'
        parts.append(s if a.get("required") else f"[{s}]" + (" …" if a.get("list") else ""))
    line = " ".join(parts)
    if o.get("stdin"): line += T(" <<'EOF'（下一行起写") + o["stdin"].split("（")[0] + T('，最后一行写 EOF）')
    return line


def help_text(name=None, prog="python3 tasks.py"):
    if name and name not in OPS: return T('没有 {0} 这个操作。有：{1}', name, T('、').join(OPS))
    out = []
    zh = lang() == "zh"
    colon, semi = ('：' if zh else ': '), ('；' if zh else '; ')   # 排版的标点按语言：英文实例不出全角
    for n in ([name] if name else OPS):
        o = OPS[n]
        out.append(f"{usage(n, prog)}\n  {help_text_of(o['help'])}")
        for k, a in o["args"].items(): out.append(f"  --{k}{colon}{help_text_of(a['help'])}" + (T('（必填）') if a.get("required") else ""))
        if o.get("stdin"): out.append(T('  标准输入：{0}', o['stdin']))
        if o.get("out"): out.append(text("ops.receipt_fields") + semi.join(f"{k}{colon}{help_text_of(v)}" for k, v in o["out"].items()))
    out.append(T('输出是一行 JSON 回执：ok 为 true 才算办成；没办成看 error 和 hint。'))
    return "\n".join(out)


def check(name, req):
    """校验一条请求的字段。返回错误文字，没问题返回空串。"""
    if not isinstance(name, str) or name not in OPS: return T('不认识的操作 {0}', name)
    for k in ("text", "rid"):   # 这两个不在参数表里（正文、请求号）：只能是文字，多行的内容从标准输入交、套接字上是 JSON 字符串
        v = req.get(k)
        if v is not None and not isinstance(v, str): return T('--{0} 要是文字', k)
    o = OPS[name]
    for k, a in o["args"].items():
        v = req.get(k)
        if a.get("required") and (v is None or v == "" or v == []): return T('{0} 少了 --{1}', name, k)
        if a.get("flag"):
            if v is not None and not isinstance(v, bool): return T('--{0} 不带值', k)
            continue
        cs = choices(a)
        if v is not None and cs and v not in cs:   # 中英文写法都认：英文输入归一成中文存盘词写回 req（协议词表），认不出才报
            canon_v = canon_choice(cs, v)
            if canon_v: req[k] = v = canon_v
        if v is not None and cs and v not in cs: return T('--{0} 只能是 {1}', k, ('、' if lang() == "zh" else ', ').join(shown(cs)))
        if a.get("list") and v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)): return T('--{0} 要是一组文字', k)
        if not a.get("list") and v is not None and not isinstance(v, str): return T('--{0} 要是文字', k)
        if isinstance(v, str) and ("\n" in v or "\r" in v): return T('--{0} 只能写一行，多行的内容从标准输入交', k)
    extra = set(req) - set(o["args"]) - {"op", "text", "rid"}
    if extra: return T('{0} 不认识这些字段：{1}', name, T('、').join(sorted(extra)))
    return ""


def receipt(ok, op, msg="", hint="", **kw):
    """命令的回执：一行 JSON。"""
    r = {"ok": bool(ok), "op": op}
    r["msg" if ok else "error"] = msg
    if hint: r["hint"] = hint
    r.update(kw)
    return json.dumps(r, ensure_ascii=False)


def payload_receipt(op, payload):
    """纯数据命令的回执仍从操作表出：形状由这条命令自己的接口约定定，不附加别家命令的 msg/op 包装。"""
    body = dict(payload or {})
    ok = bool(body.pop("ok", False))
    r = {"ok": ok}
    if not ok: r["error"] = str(body.pop("error", ""))
    r.update(body)
    return json.dumps(r, ensure_ascii=False)
