"""用量、额度、耗时统计与记账辅助。

Input:  任务模型策略、用量和历史峰值
Output: 模型档位、升级策略和资源统计函数
Pos:    tasks.py 的用量成本部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

tk: object   # tasks.py 加载本模块前放进来

__all__ = ['MODELS', 'EFFORTS', 'next_tier', 'cap_tier', 'REVIEW', 'MODEL_POLICY', 'AUTO_ASSIGN_KEYS', '_is_num', '_is_strs', '_rx_bad',
    '_norm_policy', '_policy_problems', 'policy_problem_lines', 'KEEPALIVE_MIN', 'keepalive_ok', 'keepalive_min', '_craft_tier', 'pick_model',
    'craft_of', 'sibling_drop', '_escalation_budget', 'escalate', 'handover_choice', 'Usage', 'mem_peak_like', 'QUOTA', 'WINDOW_S', 'PAUSE',
    'LIMIT_RE', 'QUOTA_MARGIN_S', 'RUNTIME_LAYERS', 'KILL_PRICE']


# 派活时主控按活儿挑模型和思考档；不在名单里的值忽略，走全局默认
MODELS = [m.lower() for m in tk.T.get("models", ["haiku", "sonnet", "opus"])]

EFFORTS = ["low", "medium", "high", "xhigh", "max"]

def next_tier(t):
    """验证没过、认输之后换到哪一档；到顶了返回 None。按生效策略的 tiers 往后走：同一个模型里思考档不高于现在的最后一档算“现在”，下一档在它后面；
    haiku 不在档位链里，回到第一档重来；别的链外模型（没写模型、别家的模型名）按站在第一档算。"""
    m, e = t.get("model"), t.get("effort")
    rank = tk.EFFORTS.index(e) if e in tk.EFFORTS else -1
    tiers = tk.MP["tiers"]
    if m == "haiku": return dict(tiers[0])
    same = [i for i, x in enumerate(tiers) if x["model"] == m]
    if not same: same, rank = [0], tk.EFFORTS.index(tiers[0]["effort"])
    cur = max([i for i in same if tk.EFFORTS.index(tiers[i]["effort"]) <= rank] or same[:1])
    return dict(tiers[cur + 1]) if cur + 1 < len(tiers) else None

def cap_tier(model, effort):
    """会话写的模型和思考档收进档位。封顶表和疑难档读 tasks.model_policy 的 cap、craft.keep_efforts（下面是缺省）：sonnet 最高 high（产品、排查这类要多想的用）；opus 写 high 改成 medium。xhigh、max 是疑难档，照写的。
    2026-11-25 主人定：从 sonnet 起步，验证不过、被退回再升，隐私和密钥靠推送前扫描和最后的评审拦。2026-11-26 主人定：画面、质感类的活从 opus 起步（见 pick_model）。"""
    top = tk.MP["cap"].get(model)
    hard = effort in tk.MP["craft"]["keep_efforts"] and model == tk.MP["tiers"][-1]["model"]   # 疑难档只认档位链顶端的模型（缺省 opus）写的
    if top in tk.EFFORTS and effort in tk.EFFORTS and tk.EFFORTS.index(effort) > tk.EFFORTS.index(top) and not hard: return model, top
    return model, effort

REVIEW = "评审"

# 模型策略的缺省值，代码里只有这一份。实例的 tasks.model_policy 写了哪项就盖哪项；形状不对的整段按这份走（_effective_policy），/status 和启动报配置错（policy_problem_lines）。
# 三档：1 sonnet medium，从这里起步；2 opus medium，验证没过两次或被退回两次才升，画面活从这里起步；3 opus xhigh，前两档解决不了的疑难（max 只在主人点名时用）。风险分只记录，不定档
# auto_roles：这些角色的模型由服务定，有验证命令、在本机跑的先用第一档，验证过不了再升
# 三件事各管各的键：手写 opus 留不留看 opus_start.allow_roles，画面活起步对哪些角色不用看 craft_skip_roles，验证没过能不能自动升档看 auto_up_skip_roles
# 云端不自动升档、不换人是执行方式的边界，不在这里；角色的起步模型只在 实例/roles/<角色>.md，也不在这里
MODEL_POLICY = {"tiers": ({"model": "sonnet", "effort": "medium"}, {"model": "opus", "effort": "medium"}, {"model": "opus", "effort": "xhigh"}), "auto_roles": ("", "开发"), "cap": {"sonnet": "high", "opus": "medium"},
                "opus_start": {"allow_roles": (REVIEW,), "fallback": {"model": "sonnet", "effort": "high"}},   # 这些角色手写 opus 才照写；别的改成 fallback。只管这一件事
                "craft": {"model": "opus", "effort": "medium", "keep_efforts": ("xhigh", "max")},   # 画面活的起步；写明这几档的不盖掉
                "craft_skip_roles": (REVIEW,),   # 画面活起步不对这些角色用：照它自己写的走
                "auto_up_skip_roles": (REVIEW,),   # 这些角色验证没过、被退回也不自动升档
                "escalation_budget": {"xhigh_factor": 2}}   # 升档时检查点按 budget_default 续一段，升到 xhigh 再乘几

AUTO_ASSIGN_KEYS = ("candidates", "roles", "front_pattern", "risk_pattern", "risk_above", "infra_stop", "lead")   # tasks.auto_assign 的键；自动选读它是下一步，现在只校验形状

def _is_num(x, low=None, high=None, integer=False):
    """配置里的数字：布尔不算，NaN、正负无穷大不算（JSON 里写得出来，乘进预算就成了无穷大），可以带上下界、要求整数。整数都是有限数，只有浮点数要查。"""
    return (isinstance(x, (int, float)) and not isinstance(x, bool) and not (isinstance(x, float) and not math.isfinite(x))
            and (low is None or x >= low) and (high is None or x <= high)
            and (not integer or isinstance(x, int) or x.is_integer()))   # 整数不转浮点数：大到转不成的整数也是整数

def _is_strs(x):
    return isinstance(x, list) and all(isinstance(y, str) for y in x)

def _rx_bad(p):
    """这段正则编不过时把错误交回去（编得过返回空串）：配置体检拿它报给主人，不悄悄当成没问题。"""
    try: re.compile(p); return ""
    except re.error as e: return e

def _norm_policy(mp):
    """tasks.model_policy 里的模型别名不分大小写（tasks.models 那边也是小写比较）：校验和生效前统一小写。只动认得出形状的，别的原样留着，让校验报键名。"""
    if not isinstance(mp, dict): return mp
    low = lambda x: x.lower() if isinstance(x, str) else x
    out = dict(mp)
    if isinstance(out.get("tiers"), list): out["tiers"] = [dict(x, model=low(x["model"])) if isinstance(x, dict) and "model" in x else x for x in out["tiers"]]
    if isinstance(out.get("cap"), dict): out["cap"] = {low(k): v for k, v in out["cap"].items()}
    for k in ("opus_start", "craft", "escalation_budget"):
        o = out.get(k)
        if isinstance(o, dict) and "model" in o: out[k] = dict(o, model=low(o["model"]))
    o = out.get("opus_start")
    if isinstance(o, dict) and isinstance(o.get("fallback"), dict) and "model" in o["fallback"]: out["opus_start"] = dict(o, fallback=dict(o["fallback"], model=low(o["fallback"]["model"])))
    return out

def _policy_problems(cfg):
    """tasks.model_policy、tasks.auto_assign 的形状错误和顶上的 chat_keepalive_min，一条一个 (配置键, 文案键, 参数)；空列表是没问题。只看传进来的这份配置，不读盘。"""
    t = cfg.get("tasks") if isinstance(cfg, dict) else None
    t = t if isinstance(t, dict) else {}
    models = [str(m).lower() for m in t["models"]] if isinstance(t.get("models"), list) and t["models"] else ["haiku", "sonnet", "opus"]
    out = []
    def bad(key, ident, **kw): out.append((key, ident, kw))
    def model_effort(key, x):
        """一档 {model, effort}：模型要在 tasks.models 里，思考档要在 EFFORTS 里。"""
        if not isinstance(x, dict) or set(x) != {"model", "effort"}: bad(key, "tier"); return
        if str(x["model"]).lower() not in models: bad(key + ".model", "model", got=x["model"])
        if x["effort"] not in tk.EFFORTS: bad(key + ".effort", "effort", got=x["effort"])
    mp = tk._norm_policy(t.get("model_policy"))   # 先统一小写再校验，报的键名也是小写的
    if "model_policy" in t:
        K = "tasks.model_policy"
        if not isinstance(mp, dict): bad(K, "object")
        else:
            for k in mp:
                if k not in tk.MODEL_POLICY and not str(k).startswith("_"): bad(f"{K}.{k}", "unknown_key")   # 下划线开头的是注释（_说明），跟 tasks.agents 一样
            if "tiers" in mp:
                ts = mp["tiers"]
                if not isinstance(ts, list): bad(K + ".tiers", "list")
                elif not 1 <= len(ts) <= 4: bad(K + ".tiers", "tiers", n=len(ts))
                else:
                    for i, x in enumerate(ts, 1): model_effort(f"{K}.tiers[{i}]", x)
            for k in ("auto_roles", "craft_skip_roles", "auto_up_skip_roles"):
                if k in mp and not tk._is_strs(mp[k]): bad(K + "." + k, "string_list")
            if "cap" in mp:
                if not isinstance(mp["cap"], dict): bad(K + ".cap", "object")
                else:
                    for m, e in mp["cap"].items():
                        if str(m).lower() not in models: bad(f"{K}.cap.{m}", "model", got=m)
                        if e not in tk.EFFORTS: bad(f"{K}.cap.{m}", "effort", got=e)
            if "opus_start" in mp:
                o = mp["opus_start"]
                if not isinstance(o, dict) or set(o) != {"allow_roles", "fallback"}: bad(K + ".opus_start", "keys", keys="allow_roles, fallback")
                else:
                    if not tk._is_strs(o["allow_roles"]): bad(K + ".opus_start.allow_roles", "string_list")
                    model_effort(K + ".opus_start.fallback", o["fallback"])
            if "craft" in mp:
                c = mp["craft"]
                if not isinstance(c, dict) or set(c) != {"model", "effort", "keep_efforts"}: bad(K + ".craft", "keys", keys="model, effort, keep_efforts")
                else:
                    if str(c["model"]).lower() not in models: bad(K + ".craft.model", "model", got=c["model"])
                    if c["effort"] not in tk.EFFORTS: bad(K + ".craft.effort", "effort", got=c["effort"])
                    if not isinstance(c["keep_efforts"], list) or not c["keep_efforts"] or not all(e in tk.EFFORTS for e in c["keep_efforts"]): bad(K + ".craft.keep_efforts", "efforts")
            if "escalation_budget" in mp:
                e = mp["escalation_budget"]
                keys = set(e) if isinstance(e, dict) else set()
                if not isinstance(e, dict) or keys not in ({"xhigh_factor"}, {"model", "xhigh_factor"}): bad(K + ".escalation_budget", "keys", keys="xhigh_factor")
                else:
                    if not tk._is_num(e["xhigh_factor"]) or e["xhigh_factor"] <= 0: bad(K + ".escalation_budget.xhigh_factor", "number", want="positive", got=e["xhigh_factor"])
    aa = t.get("auto_assign")
    if "auto_assign" in t:
        K = "tasks.auto_assign"
        if not isinstance(aa, dict): bad(K, "object")
        else:
            for k in aa:
                if k not in tk.AUTO_ASSIGN_KEYS: bad(f"{K}.{k}", "unknown_key")
            if "candidates" in aa:
                if not isinstance(aa["candidates"], list): bad(K + ".candidates", "list")
                else:
                    for i, x in enumerate(aa["candidates"], 1):
                        key = f"{K}.candidates[{i}]"
                        if not isinstance(x, dict) or set(x) != {"agent", "trial", "min_pass"}: bad(key, "keys", keys="agent, trial, min_pass"); continue
                        if not isinstance(x["agent"], str) or not tk.agents._canon_name(x["agent"]): bad(key + ".agent", "agent", got=x["agent"])
                        if not tk._is_num(x["trial"], low=0, integer=True): bad(key + ".trial", "number", want="int0", got=x["trial"])
                        if not tk._is_num(x["min_pass"], low=0, high=1): bad(key + ".min_pass", "number", want="rate", got=x["min_pass"])
            if "roles" in aa and not tk._is_strs(aa["roles"]): bad(K + ".roles", "string_list")
            for k in ("front_pattern", "risk_pattern"):
                if k in aa and (not isinstance(aa[k], str) or tk._rx_bad(aa[k])): bad(f"{K}.{k}", "regex")
            if "risk_above" in aa and not tk._is_num(aa["risk_above"], low=0, high=1): bad(K + ".risk_above", "number", want="rate", got=aa["risk_above"])
            if "infra_stop" in aa and not tk._is_num(aa["infra_stop"], low=1, integer=True): bad(K + ".infra_stop", "number", want="int1", got=aa["infra_stop"])
            if "lead" in aa and aa["lead"] != "builtin": bad(K + ".lead", "enum", allowed="builtin", got=aa["lead"])
    x = cfg.get("chat_keepalive_min") if isinstance(cfg, dict) else None
    if not tk.keepalive_ok(x): bad("chat_keepalive_min", "number", want="int0", got=x)   # 写错了按缺省走（keepalive_min），不让服务起不来
    return out

def policy_problem_lines(cfg, lang=None):
    """策略配置（tasks.model_policy、tasks.auto_assign）写错的人话，一条一行：哪个键、怎么错、按内置缺省处理。"""
    lang = lang or tk.LANG
    return [tk.i18n.tr(lang, "policy.line", cfgkey=key, error=tk.i18n.tr(lang, "policy.err." + ident, **{k: tk.i18n.tr(lang, "policy.want." + v) if k == "want" else v for k, v in kw.items()}))
            for key, ident, kw in tk._policy_problems(cfg)]

KEEPALIVE_MIN = 15   # 主人和主控私聊的常驻进程闲置几分钟收掉（chat_keepalive_min）的缺省值

def keepalive_ok(x):
    """chat_keepalive_min 写得对不对：不小于 0 的数字（0 是不留常驻进程）；写 null 当不留，和原来一样，不算写错。"""
    return x is None or tk._is_num(x, low=0)

def keepalive_min(cfg):
    """chat_keepalive_min 生效的分钟数（bridge.CHAT_KEEPALIVE_MIN）：写错了（字符串、负数、列表、布尔、NaN、无穷大）按缺省 15，不让服务起不来；
    /status 和启动体检同别的写错的配置报一行（_policy_problems）。"""
    x = cfg.get("chat_keepalive_min", tk.KEEPALIVE_MIN)
    return tk.KEEPALIVE_MIN if not tk.keepalive_ok(x) else int(x or 0)

def _craft_tier(cr, effort):
    """画面活的起步档，派活写了思考档 effort。写明 keep_efforts 里的疑难档（缺省 xhigh、max）：起步模型是档位链顶端的模型（缺省 opus）就照写
    （#113：写了 xhigh 不能被画面活的 medium 盖掉）；不是链顶的模型，疑难档只按封顶表收（疑难档只链顶照写），封顶表没这个模型就用起步档。别的都用起步档。"""
    m = cr["model"]
    if effort in cr["keep_efforts"]:
        if m == tk.MP["tiers"][-1]["model"]: return m, effort
        if tk.MP["cap"].get(m) in tk.EFFORTS: return tk.cap_tier(m, effort)
    return m, cr["effort"]

def pick_model(role, verify, ex, model="", effort="", forced=False, craft=""):
    """派活时定模型和思考档，返回 {model, effort, auto_model}。本机跑、有验证命令的开发活不听会话写的，先用 sonnet（历史上 19 个这样的活 16 个写了 opus，占 165 美元当量），
    除非主人的话派的、写明“主人指定”。别的活写了听写的、没写用角色模板，但除评审外写 opus 的改成 sonnet high；auto_up 是验证不过、被退回两次可以升档。云端跑的没有自动换人的机会。
    craft 是派活写的“画面:”（界面、图、动效、视频这类要看质感的活）：从 opus medium 起步。2026-11-26 主人定，起因：推广片三条样片，全程 sonnet 的两条和第一版首屏演示都被否，
    最接近能用的那条是 sonnet 做不成、升到 opus 才做出来的。谁标的、标的什么记在任务的 craft 里，复盘按它看 opus 占比。
    这里说的都是缺省值：档位链、哪些角色由服务定、封顶、哪些角色能从 opus 起步、画面活起步都在 tasks.model_policy（生效的是 MP），见 MODEL_POLICY。"""
    start, allow, cr, fb = tk.MP["tiers"], tk.MP["opus_start"]["allow_roles"], tk.MP["craft"], tk.MP["opus_start"]["fallback"]
    craft = craft and role not in tk.MP["craft_skip_roles"] and cr["model"] in {x["model"] for x in start} and cr["model"] in tk.MODELS   # 画面活起步不对 craft_skip_roles 里的角色用；起步模型不在档位链里、或不在 tasks.models 里就不另起
    written = effort   # 会话原来写的思考档：画面活看的是它，不看封顶以后的
    if forced and model or role not in tk.AUTO_ROLES or not verify or ex == "cloud" or not {x["model"] for x in start} <= set(tk.MODELS):
        if not forced:
            model, effort = tk.cap_tier(model or ((tk.roles().get(role) or {}).get("model") or "" if effort else ""), effort)   # 只写思考档的，按角色的模型算
            if craft: model, effort = tk._craft_tier(cr, written)
            elif model == "opus" and role not in allow: model, effort = fb["model"], fb["effort"]   # 手写 opus 只在 opus_start.allow_roles 里的角色照写，别的改成 fallback；要 opus 靠验证不过升档，或主人指定
        return {"model": model, "effort": effort, "auto_model": False, **({"auto_up": True} if not forced and role not in tk.MP["auto_up_skip_roles"] and ex != "cloud" else {})}   # 能不能自动升档只看 auto_up_skip_roles（云端一律不升）
    if craft: model, effort = tk._craft_tier(cr, written); return {"model": model, "effort": effort, "auto_model": True}
    return dict(start[0], auto_model=True)

def craft_of(v):
    """派活里“画面:”写的：要看质感的是什么画面。没写、写了不是、照抄了模板的返回空串。"""
    v = re.sub(r"\s+", " ", v or "").strip()[:80]
    return "" if not v or v.startswith(("<", "不", "否", "无", "没", "-", "—", "什么画面")) or tk.CRAFT_QUALITY_ZH in v else v

def sibling_drop(t, model):
    """验证没过、换了人的会话不再拿来分叉。"""
    p = tk._sib_path(t, ".json")
    if not os.path.exists(p): return
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t); h = (s.get("heads") or {}).get(model) or {}
        if h.get("head") != t.get("session_id"): return
        s["heads"].pop(model)
        if s.get("head") == h["head"]: s["head"] = ""
        tk.fsio.write_json(p, s, 1)

def _escalation_budget(t, up, why, cost=0):
    """换高一档时的预算：人明确写过的不动，否则至少抬到升档预算那一档的底（xhigh 再乘系数）。escalate 接手旧会话的传已经花掉的 cost；重做的新节点没花过。"""
    if tk.team_lead_task(t): return tk.lead_budget_reset(t)
    if tk.explicit_budget(t): return {}
    step = float(tk.T["budget_default"]) * (tk.MP["escalation_budget"]["xhigh_factor"] if up["effort"] == "xhigh" else 1)
    nb = round(max(t.get("budget") or 0, cost + step), 1)
    return {"budget": nb, "budget_why": tk.tr("budget.why.auto_upgrade", why=why[:80], amount=nb)}

def escalate(tid, why, out, text):
    """返工后还是没过：换高一档（sonnet → opus medium → opus xhigh）开新会话，在同一个工作树、同一个分支上接着做。返回新会话的首条提示。"""
    t = tk.load(tid)
    tk.sibling_drop(t, t.get("model"))
    got = [x for x in tk.inbox_items(tid) if x.get("kind", "指令") == "指令"]
    note = (T('\n[换人接手] 这个任务先由 {0}（思考 {1}）做，{2}，现在换你。分支上已有的提交和没提交的改动都在工作树里，先看 git log、git diff 再动手，方向不对就改掉重来。\n', t.get('model'), t.get('effort'), why) + (T('之前的负责人收到过的指令，编号 {0}，开工前逐条用 inbox 命令重新取一遍。\n', T('、').join('i%d' % x['n'] for x in got)) if got else "")
            + T('验证命令：{0}\n最近一次输出末尾：\n{1}\n之前的负责人最后写的：\n{2}\n', t.get('verify'), out[-1500:], text[-1500:]))
    cost, up = t.get("cost") or 0, tk.next_tier(t)
    kw = tk._escalation_budget(t, up, why, cost)
    t = tk.update(tid, **up, escalated=True, tier_ups=(t.get("tier_ups") or 0) + 1, verify_round=0, session_id=str(uuid.uuid4()), session_started=False,
               forked_from="", cost_base=-cost, takeover=note, **kw)
    tk.decide(T('换模型接手'), task=tk.ref(t), why=why)
    tk.event(tid, "progress", T('{0}，换 {1}（思考 {2}）接手。', why, up['model'], up['effort'])
          + (T('\n验证命令：{0}\n输出末尾：\n{1}', tk.gate.mask(t.get('verify') or '', 200), tk.cut(out or '', 800, True)) if t.get("verify") else ""))   # #94：回执里看得到为什么没过
    return tk.first_prompt(t, t.get("base", ""), False) + (t.get("accept_notice") or "")

def handover_choice(t):
    """交接链的下一家：可用、能用于这个项目、还没试过。试过谁记在 tried_agents；跳过顺序完全走 default_for，不另按名字挑。"""
    tried = list(t.get("tried_agents") or [])
    cur = tk.agent_of(t).name
    if cur not in tried: tried.append(cur)
    return tk.agents.default_for(tk._me(), "task_run", t.get("repo") or t.get("project"), skip=tried), tried, cur

class Usage(str):
    """用法提示（命令的参数写错了）：服务回给命令的调用方自己看的注记。按类型标记、不按文字猜——主控当场敲的命令回的是它时，
    bridge_marks 给结果打 usage 标，收尾时不附给主人（主人不必看主控自己的用法错）。"""

def mem_peak_like(t):
    """同仓库、同角色、同一类（方案小任务/整仓任务）别的任务见过的内存峰值；索引进来就是聚合值，不逐件扫历史。"""
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK:
        return next((v for v, i in idx.mempeaks.get(tk._TaskIndex._mem_key(t), []) if i != t.get("id")), 0)

# ---------- 花费：每轮结束记一笔（美元当量，按 API 标价折算；订阅不实付，用来比较任务大小） ----------


# ---------- 订阅额度：Claude 的 rate_limit_event 带 5 小时、7 天两个窗口的用量（整个订阅，含终端里的会话）。
# 快用完先提醒；剩余不到 1 - quota_pause 就暂停：任务退回排队，恢复后自己接着跑。暂停状态只由 bridge 写（quota_tick），这里只读 ----------
QUOTA = os.path.join(tk.STORE, "quota.json")

WINDOW_S = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}

PAUSE = os.path.join(tk.ROOT, "state", "quota_pause.json")

LIMIT_RE = re.compile(r"\s*You've hit your .{0,40}limit\b", re.I)   # 升级前就开着的单元、老 CLI 没有结构化字段，只能认这句

QUOTA_MARGIN_S = 60   # 到刷新时间再等一分钟

# ---------- 换智能体、模型、思考档（主人命令 /model，主控用 tasks.py retier） ----------
RUNTIME_LAYERS = {"主控": "ctrl"}

# 每百万 token 的标价（输入、输出、缓存读、写 1 小时、写 5 分钟），2026-11-24 用 CLI 自报的 modelUsage 反推核对（5 分钟写按标价）。只用来估没跑完那一轮
KILL_PRICE = {"opus": (4, 20, .2, 8, 5), "sonnet": (2, 10, .1, 4, 2.5), "haiku": (.1, .5, .01, .2, .125), "fable": (8, 40, .8, 16, 10)}
