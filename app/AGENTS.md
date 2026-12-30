# app/ · 目录说明（L2）

> 6.13.0 · 2026-12-28 · 维护：Yonty Bot contributors

`app/` 放运行代码和实例模板。分层见 [docs/architecture.md](../docs/architecture.md) 第 1 节；细节写文件头，增删改名更新本表。

## 主模块和拆出的模块

|文件|管什么|
|---|---|
|`bridge.py`|配置、状态和入口|
|`bridge_channels.py`|通道传输、飞书网关、任务看板|
|`bridge_turns.py`|聊天一轮|
|`bridge_keep.py`|主控私聊常驻会话与进程池|
|`bridge_marks.py`|命令记录和身份套接字|
|`bridge_commands.py`|人发的命令和派活|
|`slash_registry.py`|斜杠命令唯一登记表|
|`bridge_watch.py`|后台定时看的事|
|`bridge_routing.py`|路由和成员直达|
|`bridge_relay.py`|任务回报交上级|
|`bridge_ambient.py`|旁听|
|`bridge_perms.py`|权限执行器、卡片与菜单转发接收|
|`bridge_menu.py`|菜单卡片和“对话”按钮转发|
|`tasks.py`|任务数据、状态机、存储和命令行|
|`tasks_quota.py`|花费额度|
|`tasks_team.py`|负责人和档案|
|`tasks_run.py`|后台运行和附件行|
|`tasks_box.py`|沙箱 BoxSpec、附件拷入工作树|
|`tasks_finish.py`|闸门和收尾|
|`tasks_diag.py`|日志异常按日期类型归类|
|`tasks_cloud.py`|云端执行|
|`tasks_env.py`|环境规则配置|
|`tasks_mcp.py`|工具环境连接|
|`tasks_stream.py`|流输出回执|
|`tasks_lifecycle.py`|创建与流转|
|`tasks_tree_core.py`|任务树模型|
|`tasks_tree_needs.py`|需求与待办|
|`tasks_tree_ops.py`|交接与重做|
|`tasks_index.py`|索引与查询|
|`tasks_cost.py`|用量额度统计|
|`tasks_team_ops.py`|成员与收件箱|
|`tasks_sandbox.py`|沙箱与工作区|
|`tasks_cli.py`|子命令入口|

## 其余模块和文件

|文件|管什么|
|---|---|
|`actor.py`|发起人与任务可见操控唯一入口|
|`actions.py`|动作|
|`agent_updates.py`|Agent 版本检测、更新、自检|
|`agents.py`|智能体适配层；不可用原因|
|`agents_claude.py`|Claude 适配|
|`agents_agy_core.py`|agy 基础配置|
|`agents_agy_svc.py`|agy 服务探活|
|`agents_agy_acp.py`|agy ACP 协议|
|`agents_agy_cls.py`|agy 适配钩子|
|`agents_pi_guard.py`|Pi/ZCode 护栏|
|`agents_devin_acp.py`|Devin ACP 协议|
|`agents_devin_cloud.py`|Devin 云端|
|`agents_discover.py`|CLI 探测版本|
|`agents_avail.py`|可用性与模型|
|`agents_routing.py`|路由运行时|
|`acp.py`|ACP v1 stdio JSON-RPC 客户端|
|`config.example.json`|实例配置样例|
|`decide.py`|决策点和影子记录|
|`delivery.py`|投递|
|`deps.json`|系统依赖与 Agent 装法清单|
|`devices.py`|设备租约|
|`feishu_tasks.py`|飞书任务同步|
|`fsio.py`|实例状态原子写与删目录安全入口|
|`gate.py`|验证闸门|
|`grants.py`|读权限申请|
|`i18n.py`|中英文案、别名和实例语言|
|`keyed.py`|稳定键规范化代次登记|
|`members.py`|成员、线、触发器、审批、token、TaskScope|
|`members_names_store.py`|名录存储|
|`members_names_lookup.py`|名字查询|
|`members_projects.py`|项目绑定|
|`members_perms.py`|权限边界|
|`members_widen.py`|权限放宽|
|`members_add.py`|新增迁移|
|`members_set.py`|属性修改|
|`members_profile.py`|档案提示|
|`members_mailbox.py`|收件投递|
|`members_cli.py`|命令行|
|`projects.py`|项目合并、挪仓库、撤销、原子写|
|`ops.py`|智能体请服务办事的操作表|
|`merge_pr.py`|受控箱外合并请求合并的核心：资格与任务链判定、纯只读规则判定、--pr/--repo 解析、成员申请/主控直办/批准后执行三个入口；平台只经 tk.platforms 多态接口，审批只经 perms.ask_mergepr|
|`outbox.py`|沙箱发件箱|
|`perms.py`|权限请求和超时拒绝|
|`permcaps.py`|能力词表、工具映射、路径名单拆拼|
|`present.py`|回执展示地基|
|`proto.py`|proto.sock 常驻协议服务端与会话接线|
|`proto_handlers.py`|13 个 bot.* 方法、看板与任务清单、历史、结构化审批|
|`proto_channels.py`|渠道列举、配置、密文校验与凭据回滚|
|`proto_board.py`|看板快照、任务清单读模型与事件脱敏助手|
|`proto_wire.py`|YCP v1 纯标准库传输、事件内核|
|`psecrets.py`|项目密钥存储、指纹、迁移检查|
|`resources.py`|按资源放行|
|`replay.py`|事件脱敏录制、导出、离线回放|
|`retro.py`|复盘数据|
|`review.py`|PR 自动评审|
|`rules_size.py`|规则拼法、字节核对、换语言渲染|
|`scheduler.py`|定时任务、看门狗|
|`skillhub.py`|SkillHub 登记、哈希、挂载、完整性|
|`scrub.py`|议题草稿脱敏兜底|
|`setupjournal.py`|换入日志和回滚事务|
|`sysreq.py`|安装升级前的系统前提检查|
|`team.py`|方案、看板、停工、派活闸门|
|`tr.py`|人可见文案按实例语言翻译|
|`voice.py`|风格化互动文案层（白名单、自定义提示词）|
|`tz.py`|实例时区入口|
|`updates.py`|查装更新、新版提醒、补丁自动升|
|`upgrade.py`|`/upgrade` 升级单元与回滚|
|`webhook.py`|外部事件入口与盯着的工作|
|`wecom_gateway.mjs`|企业微信长连接网关|
|`wfpath.py`|工作流安全读取、原子写、隐私路径、凭据清单|
|`wfpath_tree.py`|路径规范、凭据判定、禁区、逐级安全打开校验|
|`wfpath_heredoc.py`|heredoc、注释、重定向解析|
|`wfpath_ind_strip.py`|间接命令剥壳与脚本切分|
|`wfpath_ind_scan.py`|间接执行结构扫描|
|`wfpath_ind_xargs.py`|xargs 与内联解释器解析|
|`wfpath_inline.py`|内联代码执行判定|
|`wfpath_writes.py`|写目标识别与校验|
|`wfpath_commit.py`|私密路径、发帖、提交说明检查|

## 子目录

|目录|放什么|
|---|---|
|`channels/`|渠道表、中立模型、能力表、渠道对象、假 IM、传输；`feishu_gateway/` 网关；`proto_app.py` 原生 app 渠道|
|`platforms/`|平台表、中立模型、能力表、GitHub/Codeup 适配器（`mr_info`/`merge_mr`）、webhook 验签、云端克隆|
|`docs-agent/`|给智能体读的说明和主题；`en/` 英文版；`recipes/` 菜谱|
|`texts/`|拆分的中英词表 JSON（`core_*.json` 等），`i18n` 合并进 `TEXT`，键重报错；`voice_styles.json` 风格模板池|
|`hooks/`|护栏钩子，见下表|
|`roles/`|角色模板（不含项目经理）；`en/` 英文|
|`rules/`|守则模板；`en/` 英文|
|`workflows/`|内置项目工作流“版本负责人”及 `en/SKILL.md`|

## hooks/ 下的钩子

|文件|拦什么|
|---|---|
|`agent_hook.py`|别家智能体总钩子|
|`agy_hook.sh`、`devin_hook.sh`|agy、Devin 钩子兜底外壳|
|`hook_failclosed.py`|护栏入口失败关闭；剥 heredoc 正文|
|`hook_supervisor.py`、`wire_check.py`|外壳监管和校验|
|`pi_guard.mjs`|Pi 护栏扩展|
|`command_guard.py`|按 `command_guard` 限制 Bash 命令|
|`device_guard.py`|设备命令红线、身份和租约|
|`git_guard.py`|git 和 gh 能做什么|
|`irreversible_gate.py`|有未取指令时先停不可逆命令|
|`lark_identity.py`|按发信人限制 lark-cli 身份|
|`wecom_guard.py`|按发信人限制 wecom-cli|
|`mcp_guard.py`|MCP 工具只给主人本人会话|
|`private_guard.py`|私密资料读取和全库搜索边界|
|`scope_guard.py`|范围-工具边界、写边界与凭据护栏|
|`scope_guard_paths.py`|路径规范化、软链与边界判定|
|`scope_guard_cred.py`|凭据名录、策略与入口判定|
|`scope_guard_cred_scan.py`|命令和参数凭据扫描|
|`scope_guard_lex.py`|shell 词法与命令拆解|
|`scope_guard_readers.py`|文件读取类命令参数解析|
|`scope_guard_classify.py`|命令读写分类和危险模式|
|`scope_guard_git.py`|git 路径和子命令检查|
|`scope_guard_eval.py`|主判定流程与回执组装|
|`task_inbox.py`|收件箱未取条目提示|
|`git/fcb-githook`|pre-push 分发、分支和密钥检查|
|`git/fcb-forward`|其余 git 钩子转发|

规则见根 `AGENTS.md`；`AGENT_ENTRIES` 见 `tests/test_rules_layers.py`。
