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
    "agents.models_usage": {"zh": "写法：/agents models [名字]｜/agents default 名字 模型 [思考档]｜/agents use 名字｜/agents use auto｜/agents refresh", "en": "Usage: /agents models [name] | /agents default name model [thinking-level] | /agents use name | /agents use auto | /agents refresh"},
    "agents.command_usage": {"zh": "写法：/agents｜/agents check｜/agents update 名字｜/agents resume 名字｜/agents models [名字]｜/agents default 名字 模型 [思考档]｜/agents use 名字｜/agents use auto｜/agents refresh。名字：{names}", "en": "Usage: /agents | /agents check | /agents update name | /agents resume name | /agents models [name] | /agents default name model [thinking-level] | /agents use name | /agents use auto | /agents refresh. Names: {names}"},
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
    "agents.choice_bad_do": {"zh": "--do 只能是 list、choose 或 default", "en": "--do must be list, choose, or default"},
    "agents.bad_default_agent": {"zh": "config.json 的 tasks.default_agent 写错了：没有这个 Agent（{name}），解析时忽略。", "en": "config.json tasks.default_agent is wrong: unknown agent ({name}); it is ignored during resolution."},
    "agents.bad_agents_order_type": {"zh": "config.json 的 tasks.agents_order 写错了：要是名字数组，解析时按缺省顺序。", "en": "config.json tasks.agents_order is wrong: it must be an array of names; the default order is used."},
    "agents.bad_agents_order_names": {"zh": "config.json 的 tasks.agents_order 里有不认识的 Agent：{names}，解析时忽略。", "en": "config.json tasks.agents_order contains unknown agents: {names}; they are ignored during resolution."},
    "agents.use_cleared": {"zh": "已清掉主人定的缺省智能体，改按顺序选。", "en": "The owner-chosen default agent was cleared; resolution falls back to the order."},
    "agents.use_config_locked": {"zh": "config.json 已经写了 tasks.default_agent，/agents use 不改它；请改配置文件。", "en": "config.json already sets tasks.default_agent; /agents use cannot override it. Edit the config file instead."},
    "agents.use_not_saved": {"zh": "。没保存。", "en": ". Not saved."},
    "agents.use_saved": {"zh": "缺省智能体定为 {label}（{name}）。存在实例 state 里，config.json 没改。", "en": "The default agent is now {label} ({name}). It is stored in the instance state; config.json was not changed."},
    "agents.no_capability": {"zh": "{label} 不具备 {capability} 能力", "en": "{label} does not provide the {capability} capability"},
    "agents.unknown_purpose": {"zh": "不认识这个用途：{purpose}", "en": "unknown purpose: {purpose}"},
    "agents.default_preferred_bad": {"zh": "{source}定的 {name} 不能用：{why}", "en": "the {source}-chosen {name} cannot be used: {why}"},
    "agents.default_none": {"zh": "没有满足 {purpose} 的缺省智能体：{reasons}", "en": "no default agent satisfies {purpose}: {reasons}"},
    "agents.default_line": {"zh": "缺省智能体：{label}（{name}）（{source}）", "en": "Default agent: {label} ({name}) ({source})"},
    "agents.default_line_none": {"zh": "缺省智能体：暂无可用", "en": "Default agent: none available"},
    "agents.source_config": {"zh": "配置", "en": "config"},
    "agents.source_owner": {"zh": "主人定的", "en": "owner-chosen"},
    "agents.source_order": {"zh": "按顺序第一家可用", "en": "first available by order"},
    "agents.bad_assignment": {"zh": "{kind} 要写成 名字=值，几个用逗号分开：{value}", "en": "write {kind} as name=value, comma-separated: {value}"},
    "agents.not_in_repo": {"zh": "{label} 的配置不含这个仓库（{repo}）", "en": "{label} is not configured for this repository ({repo})"},
    "agents.model_unknown": {"zh": "{model} 不在 {label} 的模型清单里", "en": "{model} is not in {label}'s model list"},
    "agents.model_not_allowed": {"zh": "{model} 不符合代办规则：只有免费模型、订阅制清单内模型，或主人已定的默认模型", "en": "{model} is not allowed for delegated use: only a free model, a listed subscription model, or the owner's chosen default qualifies"},
    "agents.choice_reason": {"zh": "{name}：{why}", "en": "{name}: {why}"},
    "agents.choice_note": {"zh": "推荐 {recommended}，实际用 {agent}，因为{why}", "en": "recommended {recommended}; using {agent} because {why}"},
    "agents.choice_none": {"zh": "没有可用的智能体：{reasons}", "en": "no usable agent: {reasons}"},
    "ops.agents.help": {"zh": "智能体可用清单、按顺序选用和缺省智能体查询（只读，不触发探测）", "en": "list usable agents, choose one in order, and query the default agent (read-only; never probes)"},
    "ops.agents.do": {"zh": "list 列全部；choose 按推荐和备选选一家；default 查缺省智能体", "en": "list shows all; choose picks one in order; default resolves the default agent"},
    "ops.agents.prefer": {"zh": "优先推荐用的智能体（choose 必填）", "en": "preferred agent (required for choose)"},
    "ops.agents.fallback": {"zh": "备选智能体，几个用逗号分开", "en": "fallback agents, comma-separated"},
    "ops.agents.repo": {"zh": "项目短名：查这家的配置是否含这个仓库", "en": "project short name: check whether the agent is configured for this repository"},
    "ops.agents.model": {"zh": "指定模型，写成 名字=模型，几个用逗号分开", "en": "model overrides as name=model, comma-separated"},
    "ops.agents.effort": {"zh": "指定思考档，写成 名字=档，几个用逗号分开", "en": "effort overrides as name=effort, comma-separated"},
    "ops.agents.purpose": {"zh": "缺省智能体的用途：ctrl_chat、member_chat、task_run、accept、ambient、compact、retro、cloud_launch、terminal_handoff", "en": "default-agent purpose: ctrl_chat, member_chat, task_run, accept, ambient, compact, retro, cloud_launch, terminal_handoff"},
    "ops.outbox_wait": {"zh": "写进发件箱了，但还没等到服务的回执。别重复提交，过一会儿再看。", "en": "the request was written to the outbox, but the service reply has not arrived; do not resubmit yet—check again later"},
    "key.bad": {"zh": "稳定键不合规：1–64 位，只用字母、数字和 . _ - :（例 pack.v1_daily:am）", "en": "invalid stable key: use 1-64 characters from letters, digits and . _ - : (example pack.v1_daily:am)"},
    "key.help": {"zh": "稳定键：1–64 位，字母数字和 . _ - :；模板包重复提交同一个键时不建第二份，内容变了按键更新", "en": "stable key: 1-64 characters from letters, digits and . _ - :; resubmitting the same key does not create a duplicate, and changed content updates by key"},
    "ops.out.ref.trigger": {"zh": "触发器编号", "en": "trigger ref"},
    "ops.out.changed.trigger": {"zh": "created 新建；none 内容没变；updated 按键更新", "en": "created: newly created; none: unchanged; updated: updated by key"},
    "ops.out.status.trigger": {"zh": "当前启停状态：active 在跑、paused 暂停、stopped 停了、proposed 等批准；同键提交不改变它", "en": "current run state: active, paused, stopped, or proposed; resubmitting the same key never changes it"},
    "ops.receipt_fields": {"zh": "  回执字段：", "en": "  receipt fields: "},
    "common.none": {"zh": "无", "en": "none"},
    "help.webhook.cmd": {"zh": "外部事件", "en": "external events"},
    "help.webhook.desc": {"zh": "用 webhook 接；接通后说交给谁", "en": "received with webhook; after connecting, say who should handle them"},
    "hook.kind.hmac": {"zh": "转发器", "en": "your forwarder"},
    "hook.kind.github": {"zh": "GitHub", "en": "GitHub"},
    "hook.kind.x": {"zh": "X", "en": "X"},
    "hook.list.none": {"zh": "还没有外部事件来源。", "en": "No external event sources yet."},
    "hook.list.head": {"zh": "外部事件来源：", "en": "External event sources:"},
    "hook.list.row": {"zh": "- {name}｜{kind}｜{origin}｜{state}｜/hook/{name}", "en": "- {name} | {kind} | {origin} | {state} | /hook/{name}"},
    "hook.origin.config": {"zh": "config.json 里的", "en": "from config.json"},
    "hook.origin.managed": {"zh": "服务管的", "en": "service-managed"},
    "hook.state.detail": {"zh": "（缺密钥或监听没起来）", "en": " (missing secret or listener is down)"},
    "hook.listen": {"zh": "本机监听：{listen}{state}", "en": "Local listener: {listen}{state}"},
    "hook.listen.none": {"zh": "没有", "en": "none"},
    "hook.listen.state": {"zh": "，{state}", "en": ", {state}"},
    "hook.perm.what": {"zh": "要做什么：新增来源 {name}（{kind_label}），接收地址路径 /hook/{name}", "en": "Requested action: add source {name} ({kind_label}), received at /hook/{name}"},
    "hook.perm.service": {"zh": "服务会做：验签、去重、限制频率（每分钟最多 {rate} 次）；事件只当材料，不授权任何操作", "en": "The service will verify signatures, deduplicate events, and cap the rate at {rate} events per minute; events are input only and grant no permission to act"},
    "hook.perm.change_existing": {"zh": "会改什么：来源和密钥写进 state/；这个来源并入现有本机监听 {listen}（只听本机）", "en": "What changes: the source and secret are stored in state/, and this source is added to the existing local listener {listen} (localhost only)"},
    "hook.perm.change_fixed": {"zh": "会改什么：来源和密钥写进 state/；服务在本机 {listen} 开始监听（只听本机；端口被占用时不会接通）", "en": "What changes: the source and secret are stored in state/, and the service starts listening on {listen} on this machine (localhost only; if the port is busy, the source is not connected)"},
    "hook.perm.change_auto": {"zh": "会改什么：来源和密钥写进 state/；服务在本机 {listen} 开始监听（只听本机；端口被占用时改用空端口）", "en": "What changes: the source and secret are stored in state/, and the service starts listening on {listen} on this machine (localhost only; if the port is busy, a free port is used instead)"},
    "hook.perm.risk": {"zh": "风险：知道密钥的人能伪造这个来源的事件；伪造事件也只是材料，不会新增权限，成员或任务仍按原有权限处理", "en": "Risk: anyone who knows the secret can forge events for this source; forged events are still only material, grant no extra permissions, and are handled only within the receiving member or task's existing permissions"},
    "hook.perm.why": {"zh": "用途：{why}", "en": "Purpose: {why}"},
    "hook.perm.detail": {"zh": "细节：验法 {kind}{xnote}；密钥指纹 {fingerprint}（密钥本身只存 state/）", "en": "Details: verification method {kind}{xnote}; secret fingerprint {fingerprint} (the secret itself is stored only in state/)"},
    "hook.perm.xnote": {"zh": "（X 直推，服务自己答 CRC）", "en": " (X direct push; the service answers CRC itself)"},
    "hook.perm.next": {"zh": "批准后下一步：告诉主控把事件交给哪个成员或任务。", "en": "After approval, the next step is to tell the controller which member or task should receive the events."},
    "hook.apply.connected": {"zh": "来源 {name} 接上了：本机服务已在 {url} 接收事件。", "en": "Source {name} is connected: the service on this machine is receiving events at {url}."},
    "hook.apply.next": {"zh": "下一步直接告诉我，例如：“{example}”。公网入口需要把 https://你的域名/hook/{name} 转到这个本机地址。", "en": "Next, tell me directly, for example: “{example}”. Your public endpoint needs to forward https://your-domain/hook/{name} to this local address."},
    "hook.apply.example_github": {"zh": "{name} 的 pull_request 事件交给 Max", "en": "give pull_request events from {name} to Max"},
    "hook.apply.example_other": {"zh": "{name} 的事件交给 Max", "en": "give events from {name} to Max"},
    "trigger.perm.intro": {"zh": "触发器：{ref}（成员 {member}，稳定键 {stable_key}）", "en": "Trigger: {ref} (member {member}, stable key {stable_key})"},
    "trigger.perm.sensitive": {"zh": "这次更新涉及要主人批准的部分：{fields}", "en": "This update changes parts that require owner approval: {fields}"},
    "trigger.perm.old_live": {"zh": "批下来之前，现在生效的旧内容不变；批准后才整份换成下面这份。", "en": "Until it is approved, the current live content stays unchanged; after approval, it is replaced as a whole with the content below."},
    "trigger.perm.when": {"zh": "时间表：{when}", "en": "Schedule: {when}"},
    "trigger.perm.brief": {"zh": "任务书：{brief}", "en": "Brief: {brief}"},
    "trigger.perm.verify": {"zh": "验证：{verify}", "en": "Verification: {verify}"},
    "trigger.perm.probe": {"zh": "探针：{probe}", "en": "Probe: {probe}"},
    "trigger.perm.read": {"zh": "范围-读：{items}", "en": "Read scope: {items}"},
    "trigger.perm.tools": {"zh": "范围-工具：{items}", "en": "Tool scope: {items}"},
    "trigger.perm.mcp": {"zh": "范围-MCP：{items}", "en": "MCP scope: {items}"},
    "trigger.perm.devices": {"zh": "范围-设备：{items}", "en": "Device scope: {items}"},
    "trigger.perm.actions": {"zh": "范围-动作：{items}", "en": "Action scope: {items}"},
    "trigger.perm.title": {"zh": "{by} 要更新触发器 {ref}", "en": "{by} wants to update trigger {ref}"},
    "trigger.perm.reply": {"zh": "定时触发器 {ref} 的更新涉及需要主人批准的内容，已交权限请求 {pid}；批下来之前旧内容继续生效。", "en": "The update to scheduled trigger {ref} changes content that requires owner approval; permission request {pid} was submitted. The old content stays live until approval."},
    "trigger.list.key": {"zh": "，键 {stable_key}", "en": ", key {stable_key}"},
    "trigger.list.pending": {"zh": "，生效版 {live}｜待批版 {pending}（{fields}）", "en": ", live version {live} | pending version {pending} ({fields})"},
    "schedule.keyed.project_mismatch": {"zh": "定时任务没改：{ref} 是 {old_project} 的，这次交的仓库在 {project}。", "en": "Scheduled task unchanged: {ref} belongs to {old_project}, but this submission is for a repository in {project}."},
    "schedule.keyed.state": {"zh": "定时任务没改：{ref} 现在是 {status}。", "en": "Scheduled task unchanged: {ref} is currently {status}."},
    "schedule.keyed.noop": {"zh": "定时任务 {ref}「{name}」已经是最新的，没动。", "en": "Scheduled task {ref} '{name}' is already up to date; nothing changed."},
    "schedule.keyed.state_kept": {"zh": "这条现在是 {status}；同键提交只换内容，没改启停。", "en": "It is currently {status}; resubmitting the key changed content only, not its run state."},
    "schedule.keyed.pending_same": {"zh": "定时任务 {ref}「{name}」的这份更新已经在等主人批，没再交一份。", "en": "This update to scheduled task {ref} '{name}' is already waiting for owner approval; it was not submitted again."},
    "schedule.keyed.pending_sensitive": {"zh": "定时任务 {ref}「{name}」的更新涉及需要主人批准的内容（{fields}）：先存成待批更新，批下来之前旧内容继续生效。", "en": "The update to scheduled task {ref} '{name}' changes content that requires owner approval ({fields}): it is stored as a pending update, and the old content stays live until approval."},
    "schedule.keyed.missing": {"zh": "{ref} 不在了，没执行。", "en": "{ref} no longer exists; nothing was executed."},
    "schedule.keyed.stale": {"zh": "这份待批内容已被新内容取代，没执行。", "en": "This pending content has been superseded by newer content; nothing was executed."},
    "schedule.keyed.candidate_missing": {"zh": "待批内容不在了，没执行。", "en": "The pending content no longer exists; nothing was executed."},
    "schedule.keyed.probe_changed": {"zh": "探针命令或脚本在批准后又变了：没执行。重新提交让主人再看一遍", "en": "The probe command or script changed after approval: nothing was executed. Resubmit it so the owner can review it again"},
    "schedule.keyed.approved": {"zh": "{ref} 按主人批准的新内容更新了。", "en": "{ref} was updated with the new content approved by the owner."},
    "schedule.keyed.denied": {"zh": "{ref} 这次更新没批，旧内容继续生效。", "en": "This update to {ref} was not approved; the old content stays live."},
    "perms.superseded": {"zh": "这条已被新内容取代，请看新的那条", "en": "This request has been superseded by newer content; see the newer one"},
    "perms.fp_result": {"zh": "内容指纹不一致，拒绝执行", "en": "content fingerprint mismatch; execution refused"},
    "perms.fp_reply": {"zh": "{pid} 的内容指纹跟主人看到的那一份不一致，已拒绝执行；请让它重新提交。", "en": "The content fingerprint of {pid} does not match what the owner saw, so execution was refused; ask the requester to submit it again."},
    "ops.skillhub.help": {"zh": "SkillHub：登记项目的 skill，挂载或卸载到项目；list 都能看，写操作只在主人私聊这条链上用", "en": "SkillHub: register project skills and mount or unmount them for projects; list is readable, changes only on the owner's private controller chain"},
    "ops.skillhub.do": {"zh": "register 登记；list 列出；mount/unmount 挂载/卸载；delete 删除", "en": "register, list, mount, unmount or delete"},
    "ops.skillhub.name": {"zh": "skill 名：小写字母、数字、短横线，1 到 40 字", "en": "skill name: lowercase letters, digits and hyphens, 1-40 characters"},
    "ops.skillhub.from": {"zh": "register：要登记的目录，里面要有 SKILL.md", "en": "register: source directory containing SKILL.md"},
    "ops.skillhub.project": {"zh": "mount/unmount：项目短名", "en": "mount/unmount: project short name"},
    "ops.skillhub.replace": {"zh": "同名内容不同的 skill 允许替换", "en": "replace a different skill registered under the same name"},
    "skillhub.mounted": {"zh": "## 已挂载的 skill\n\n{rows}", "en": "## Mounted skills\n\n{rows}"},
    "skillhub.row": {"zh": "- {name}：{summary}。SKILL.md：{path}", "en": "- {name}: {summary}. SKILL.md: {path}"},
    "skillhub.alert": {"zh": "SkillHub 的 {name} 内容跟登记哈希对不上，新任务没有挂载它；检查实例目录的 skillhub/{name}，确认后用 skillhub register --replace 重新登记。", "en": "SkillHub skill {name} no longer matches its registered hash, so new tasks did not mount it; inspect skillhub/{name} in the instance directory and register it again with --replace if the change is intended."},
    "skillhub.timeout": {"zh": "SkillHub 为项目 {project} 准备任务工作树超过 {seconds} 秒，这次任务没有挂载 skill、照常启动；请检查是否有登记或挂载操作卡住。", "en": "SkillHub spent more than {seconds} seconds preparing a task worktree for project {project}; this task started without mounted skills. Check whether a register or mount operation is stuck."},
    "timezone.beijing": {"zh": "北京时间", "en": "Beijing time"},
    "timezone.other": {"zh": "{name}", "en": "{name}"},
    "schedule.bad_when": {"zh": "定时任务没建：时间表看不懂。可以写“每天 09:00”“每 30 分钟”“cron 0 9 * * *”“一次 2026-12-01 09:00”或“自定 最短 10 分钟 最长 1 天”。", "en": "Scheduled task not created: I cannot understand the schedule. Use “每天 09:00” (daily at 09:00), “每 30 分钟” (every 30 minutes), “cron 0 9 * * *”, “一次 2026-12-01 09:00” (run once), or “自定 最短 10 分钟 最长 1 天” (self-paced with bounds)."},
    "schedule.when.daily": {"zh": "每天 {hm}", "en": "daily at {hm}"},
    "schedule.when.every": {"zh": "每 {duration}", "en": "every {duration}"},
    "schedule.when.once": {"zh": "一次 {at}", "en": "once at {at}"},
    "schedule.when.self": {"zh": "自定节奏（最短 {min}，最长 {max}）", "en": "self-paced (minimum {min}, maximum {max})"},
    "schedule.when.cron_complex": {"zh": "按 cron 规则运行", "en": "on a custom cron schedule"},
    "schedule.when.cron_suffix": {"zh": "（{tz}；cron {expr}）", "en": " ({tz}; cron {expr})"},
    "schedule.when.tz_suffix": {"zh": "（{tz}）", "en": " ({tz})"},
    "schedule.when.weekly": {"zh": "每周{day} {hm}", "en": "every {day} at {hm}"},
    "schedule.weekday.0": {"zh": "日", "en": "Sunday"},
    "schedule.weekday.1": {"zh": "一", "en": "Monday"},
    "schedule.weekday.2": {"zh": "二", "en": "Tuesday"},
    "schedule.weekday.3": {"zh": "三", "en": "Wednesday"},
    "schedule.weekday.4": {"zh": "四", "en": "Thursday"},
    "schedule.weekday.5": {"zh": "五", "en": "Friday"},
    "schedule.weekday.6": {"zh": "六", "en": "Saturday"},
    "schedule.next": {"zh": "下次 {time}（{tz}）", "en": "next run {time} ({tz})"},
    "schedule.next.none": {"zh": "下一次未定", "en": "next run not scheduled"},
    "schedule.next.paused": {"zh": "恢复后按原时间继续；恢复：{cmd}", "en": "resumes at the original schedule after it is resumed; resume: {cmd}"},
    "schedule.next.proposed": {"zh": "批准后才会运行；批准：{cmd}", "en": "runs only after approval; approve: {cmd}"},
    "schedule.next.stopped": {"zh": "不会再运行", "en": "will not run again"},
    "schedule.executor.lead": {"zh": "项目主负责人", "en": "the project lead"},
    "schedule.state.running": {"zh": "正在执行", "en": "running now"},
    "schedule.row": {"zh": "{ref}「{name}」：{title}；{when}，{status}，交给{member}；{next}；跑过 {runs} 次", "en": "{ref} '{name}': {title}; {when}, {status}, assigned to {member}; {next}; {runs} completed runs"},
    "schedule.row.full_suffix": {"zh": "｜连续失败 {fails} 次｜验证：{verify}", "en": " | consecutive failures: {fails} | verification: {verify}"},
    "schedule.list.empty": {"zh": "还没有定时任务。直接告诉我，例如：“每天早上 9 点看一下 demo-shop 的 CI，有红就告诉我；只读。”", "en": "No scheduled tasks yet. Tell me directly, for example: “Every morning at 9, check demo-shop CI and tell me if anything is red; read-only.”"},
    "schedule.usage.user": {"zh": "你能发：`/schedules` 看全部；`/schedule pause 短名#SN` 暂停；`/schedule resume 短名#SN` 恢复；`/schedule stop 短名#SN` 停用（之后不会再运行；历史还在）；`/schedule approve 短名#SN` 批准。", "en": "You can send: `/schedules` to list all; `/schedule pause short-name#SN` to pause; `/schedule resume short-name#SN` to resume; `/schedule stop short-name#SN` to disable (it will not run again; history is kept); `/schedule approve short-name#SN` to approve."},
    "schedule.usage.unknown": {"zh": "看不懂“{verb}”：这里只能写 pause、resume、stop、approve。例子：`/schedule pause proj#S1`。", "en": "Cannot understand “{verb}”: use pause, resume, stop, or approve. Example: `/schedule pause proj#S1`."},
    "schedule.command.result": {"zh": "{ref}「{name}」现在是：{status}；{next}。", "en": "{ref} '{name}' is now: {status}; {next}."},
    "schedule.command.stop_result": {"zh": "{ref}「{name}」已停用：之后不会再运行；历史还在。", "en": "{ref} '{name}' has been disabled: it will not run again; its history is kept."},
    "schedule.created": {"zh": "定时任务 {ref}「{name}」{action}：{when}，{next}。", "en": "Scheduled task {ref} '{name}' {action}: {when}, {next}."},
    "schedule.action.create": {"zh": "建好了", "en": "created"},
    "schedule.action.replace": {"zh": "改好了，内容整份换成了这次的", "en": "updated as a whole replacement"},
    "trigger.session.continue": {"zh": "沿用{member}之前的经验", "en": "continues with {member}'s previous experience"},
    "trigger.session.new": {"zh": "每次新开一个会话", "en": "starts a new session each time"},
    "trigger.added.tail": {"zh": "内容是“{brief}”，交给{member}执行，{session_text}，权限不超出{member}已有范围。", "en": "Task: “{brief}”. Assigned to {member}: {session_text}; permissions stay within {member}'s approved scope."},
    "trigger.source.added": {"zh": "{ref}：当 {source} 的事件{match}时，交给{member}做“{brief}”；{status}，{session_text}。", "en": "{ref}: when an event from {source} {match}occurs, {member} will handle: “{brief}”; {status}; {session_text}."},
    "trigger.match.contains": {"zh": "含“{match}”", "en": "matching “{match}” "},
    "trigger.match.any": {"zh": "到来", "en": ""},
    "trigger.list.schedule_row": {"zh": "- {ref}「{name}」：{title}；{when}交给{member}，{status}，{next}；{session_text}", "en": "- {ref} '{name}': {title}; {when}, assigned to {member}, {status}, {next}; {session_text}"},
    "trigger.list.source_row": {"zh": "- {ref}：当 {source} 的事件{match}时，交给{member}做“{brief}”；{status}，{session_text}", "en": "- {ref}: when an event from {source} {match}occurs, {member} will handle: “{brief}”; {status}; {session_text}"},
    "trigger.list.empty": {"zh": "成员身上还没挂触发器。直接告诉我，例如：“让 Max 每天 09:00 看一次数据”。", "en": "No triggers are attached to members yet. Tell me directly, for example: “Ask Max to check the data every day at 09:00”."},
    "trigger.stopped": {"zh": "{ref} 已停止：之后不会再触发；已经跑过的历史还在。", "en": "{ref} has been stopped: it will not trigger again; its past run history is kept."},
    "time.none": {"zh": "无", "en": "none"},
    "time.today": {"zh": "今天 {hm}", "en": "today at {hm}"},
    "time.tomorrow": {"zh": "明天 {hm}", "en": "tomorrow at {hm}"},
    "time.yesterday": {"zh": "昨天 {hm}", "en": "yesterday at {hm}"},
    "time.just_now": {"zh": "刚刚", "en": "just now"},
    "time.minute_ago": {"zh": "{n} 分钟前", "en": "{n} minute ago"},
    "time.minutes_ago": {"zh": "{n} 分钟前", "en": "{n} minutes ago"},
    "duration.under_minute": {"zh": "不到 1 分钟", "en": "under 1 minute"},
    "duration.minute": {"zh": "{n} 分钟", "en": "{n} minute"},
    "duration.minutes": {"zh": "{n} 分钟", "en": "{n} minutes"},
    "duration.hour": {"zh": "{n} 小时", "en": "{n} hour"},
    "duration.hours": {"zh": "{n} 小时", "en": "{n} hours"},
    "duration.day": {"zh": "{n} 天", "en": "{n} day"},
    "duration.days": {"zh": "{n} 天", "en": "{n} days"},
    "duration.about": {"zh": "约 {text}", "en": "about {text}"},
    "fold.more": {"zh": "…还有 {n} 行", "en": "… {n} more line"},
    "fold.mores": {"zh": "…还有 {n} 行", "en": "… {n} more lines"},
    "fold.more_cmd": {"zh": "…还有 {n} 行，{cmd} 看全部", "en": "… {n} more line; see all with {cmd}"},
    "fold.mores_cmd": {"zh": "…还有 {n} 行，{cmd} 看全部", "en": "… {n} more lines; see all with {cmd}"},
    "status.unknown": {"zh": "状态未知", "en": "unknown state"},
    "path.instance": {"zh": "实例", "en": "instance"},
    "path.worktree": {"zh": "任务工作树", "en": "task worktree"},
    "path.workdir": {"zh": "工作目录", "en": "work directory"},
}

# 协议词只存稳定英文标识；中文现状、英文写法和遗留写法都是别名。legacy 留空也要有这一栏：旧状态里的写法永久认。
PROTOCOL_ALIASES = {
    "layer": {
        "ctrl": {"zh": ["主控"], "en": ["controller"], "legacy": ["control"]},
    },
    "reset": {
        "reset": {"zh": ["默认"], "en": ["default"], "legacy": []},
    },
    "actor": {
        "owner": {"zh": ["主人"], "en": ["owner"], "legacy": []},
        "system": {"zh": ["系统"], "en": ["system"], "legacy": []},
        "service": {"zh": ["服务"], "en": ["service"], "legacy": []},
    },
    "session": {
        "continue": {"zh": ["接着"], "en": ["continue"], "legacy": []},
        "new": {"zh": ["新开"], "en": ["new"], "legacy": []},
    },
    "perm": {
        "config": {"zh": ["改配置"], "en": ["config change"], "legacy": []},
        "timeout_auto_deny": {"zh": ["超时自动拒绝"], "en": ["automatic denial on timeout"], "legacy": []},
    },
    "trigger": {
        "member_exit": {"zh": ["成员退场"], "en": ["member retired"], "legacy": []},
    },
    "sched_field": {
        "name": {"zh": ["名字"], "en": ["name"], "legacy": []},
        "title": {"zh": ["标题"], "en": ["title"], "legacy": []},
        "brief": {"zh": ["任务书"], "en": ["brief"], "legacy": []},
        "role": {"zh": ["角色"], "en": ["role"], "legacy": []},
        "model": {"zh": ["模型"], "en": ["model"], "legacy": []},
        "effort": {"zh": ["思考"], "en": ["effort"], "legacy": []},
        "verify": {"zh": ["验证"], "en": ["verify"], "legacy": []},
        "to": {"zh": ["发给"], "en": ["to"], "legacy": []},
        "read": {"zh": ["范围-读"], "en": ["read scope"], "legacy": []},
        "tools": {"zh": ["范围-工具"], "en": ["tool scope"], "legacy": []},
        "mcp": {"zh": ["范围-MCP"], "en": ["MCP scope"], "legacy": []},
        "devices": {"zh": ["范围-设备"], "en": ["device scope"], "legacy": []},
        "actions": {"zh": ["范围-动作"], "en": ["action scope"], "legacy": []},
        "probe": {"zh": ["探针"], "en": ["probe"], "legacy": []},
        "probe_every": {"zh": ["探针频率"], "en": ["probe frequency"], "legacy": []},
    },
    "status_task": {
        "pending": {"zh": ["等批准"], "en": ["waiting for approval"], "legacy": ["待批"]},
        "approved": {"zh": ["排队中"], "en": ["queued"], "legacy": []},
        "running": {"zh": ["进行中"], "en": ["running"], "legacy": []},
        "waiting": {"zh": ["等回复"], "en": ["waiting for a reply"], "legacy": []},
        "done": {"zh": ["完成"], "en": ["completed"], "legacy": ["已完成"]},
        "failed": {"zh": ["失败"], "en": ["failed"], "legacy": []},
        "lost": {"zh": ["已中断"], "en": ["interrupted"], "legacy": ["中断"]},
        "cancelled": {"zh": ["已取消"], "en": ["cancelled"], "legacy": []},
        "rejected": {"zh": ["未批准"], "en": ["not approved"], "legacy": ["没批"]},
        "expired": {"zh": ["已过期"], "en": ["expired"], "legacy": ["过期作废"]},
    },
    "status_schedule": {
        "active": {"zh": ["已启用"], "en": ["enabled"], "legacy": ["在跑"]},
        "proposed": {"zh": ["等批准"], "en": ["waiting for approval"], "legacy": ["提议中（等主人批）"]},
        "paused": {"zh": ["已暂停"], "en": ["paused"], "legacy": ["暂停"]},
        "stopped": {"zh": ["已停用"], "en": ["disabled"], "legacy": ["停了"]},
        "done": {"zh": ["已完成"], "en": ["completed"], "legacy": ["跑完了"]},
    },
    "status_trigger": {
        "active": {"zh": ["已启用"], "en": ["enabled"], "legacy": ["在跑"]},
        "proposed": {"zh": ["等批准"], "en": ["waiting for approval"], "legacy": ["提议中（等主人批）"]},
        "paused": {"zh": ["已暂停"], "en": ["paused"], "legacy": ["暂停"]},
        "stopped": {"zh": ["已停止"], "en": ["stopped"], "legacy": ["停了"]},
        "done": {"zh": ["已完成"], "en": ["completed"], "legacy": ["跑完了"]},
    },
    "status_member": {
        "active": {"zh": ["在岗"], "en": ["active"], "legacy": []},
        "retired": {"zh": ["已退场"], "en": ["retired"], "legacy": ["退场"]},
    },
    "status_perm": {
        "pending": {"zh": ["等批准"], "en": ["waiting for approval"], "legacy": []},
        "deciding": {"zh": ["正在办理"], "en": ["being processed"], "legacy": ["正在办"]},
        "allowed": {"zh": ["已允许"], "en": ["allowed"], "legacy": ["允许"]},
        "denied": {"zh": ["已拒绝"], "en": ["denied"], "legacy": ["拒绝"]},
        "expired": {"zh": ["已超时"], "en": ["expired"], "legacy": ["超时"]},
        "superseded": {"zh": ["已被取代"], "en": ["superseded"], "legacy": []},
    },
    "status_source": {
        "active": {"zh": ["在收"], "en": ["listening"], "legacy": []},
        "inactive": {"zh": ["没在收"], "en": ["not listening"], "legacy": []},
        "paused": {"zh": ["已暂停"], "en": ["paused"], "legacy": []},
        "stopped": {"zh": ["已停止"], "en": ["stopped"], "legacy": ["停了"]},
    },
    "status_agent": {
        "ok": {"zh": ["可用"], "en": ["available"], "legacy": []},
        "disabled": {"zh": ["已关闭"], "en": ["disabled"], "legacy": []},
        "not_installed": {"zh": ["未安装"], "en": ["not installed"], "legacy": []},
        "not_configured": {"zh": ["未配置"], "en": ["not configured"], "legacy": ["没配"]},
        "missing_config": {"zh": ["缺配置"], "en": ["missing configuration"], "legacy": []},
        "not_logged_in": {"zh": ["未登录"], "en": ["not logged in"], "legacy": []},
        "unusable": {"zh": ["不可用"], "en": ["unusable"], "legacy": []},
        "no_model": {"zh": ["未定模型"], "en": ["no model selected"], "legacy": []},
        "paused": {"zh": ["已暂停"], "en": ["paused"], "legacy": []},
        "not_ready": {"zh": ["未就绪"], "en": ["not ready"], "legacy": []},
        "config_error": {"zh": ["配置有误"], "en": ["configuration error"], "legacy": []},
        "unknown": {"zh": ["不认识"], "en": ["unknown"], "legacy": []},
    },
    "status_upgrade": {
        "queued": {"zh": ["排队准备"], "en": ["queued"], "legacy": []},
        "running": {"zh": ["正在升级"], "en": ["upgrading"], "legacy": []},
        "announce": {"zh": ["等待重启"], "en": ["waiting to restart"], "legacy": []},
        "restarting": {"zh": ["正在重启"], "en": ["restarting"], "legacy": []},
        "rolling_back": {"zh": ["正在回滚"], "en": ["rolling back"], "legacy": []},
        "done": {"zh": ["已完成"], "en": ["completed"], "legacy": []},
        "failed": {"zh": ["失败"], "en": ["failed"], "legacy": []},
        "rolled_back": {"zh": ["已回滚"], "en": ["rolled back"], "legacy": []},
        "uptodate": {"zh": ["已是最新"], "en": ["up to date"], "legacy": []},
    },
    "decision": {
        "perm_request": {"zh": ["权限请求"], "en": ["permission request"], "legacy": []},
        "perm_request_updated": {"zh": ["权限请求换新版"], "en": ["permission request replaced"], "legacy": []},
        "perm_request_withdrawn": {"zh": ["权限请求作废"], "en": ["permission request withdrawn"], "legacy": []},
        "perm_rule_skipped": {"zh": ["权限规则不套用"], "en": ["permission rule not applied"], "legacy": []},
        "perm_fingerprint_changed": {"zh": ["内容指纹变了"], "en": ["content fingerprint changed"], "legacy": []},
        "perm_fingerprint_mismatch": {"zh": ["权限内容指纹不一致"], "en": ["permission content fingerprint mismatch"], "legacy": []},
        "schedule_keyed_approved": {"zh": ["定时按键更新批准"], "en": ["keyed schedule update approved"], "legacy": []},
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
