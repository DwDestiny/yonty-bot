# app/ · 目录说明（L2）

> 5.0.3 · 2026-12-07 · 维护：Yonty Bot contributors

`app/` 放运行代码和实例模板：服务、任务、钩子护栏、守则和角色模板、给智能体读的产品说明。层次见 [docs/architecture.md](../docs/architecture.md) 第 1 节。

## 主模块和拆出的模块

| 文件 | 管什么 |
|---|---|
| `bridge.py` | 配置、状态和入口 |
| `bridge_channels.py` | 通道的底层传输：lark-cli、飞书共享网关和企微网关子进程、飞书任务和看板；回复转给渠道对象 |
| `bridge_turns.py` | 聊天一轮 |
| `bridge_keep.py` | 主控私聊的常驻进程：会话进程的起、写、读、关和全实例的池子 |
| `bridge_marks.py` | 命令记录和身份套接字 |
| `bridge_commands.py` | 人发的命令和派活 |
| `slash_registry.py` | 斜杠命令唯一登记表 |
| `bridge_watch.py` | 后台定时看的事 |
| `bridge_routing.py` | 路由和成员直达 |
| `bridge_relay.py` | 任务回报交上级 |
| `bridge_ambient.py` | 旁听 |
| `bridge_perms.py` | 权限执行器、卡片和菜单公开入口转发、卡片事件接收进程 |
| `bridge_menu.py` | 菜单卡片和“对话”按钮公开入口转发 |
| `tasks.py` | 任务数据、状态机、存储和命令行 |
| `tasks_quota.py` | 花费额度 |
| `tasks_team.py` | 负责人和档案 |
| `tasks_run.py` | 后台运行；开工提示里的附件行 |
| `tasks_box.py` | 沙箱（BoxSpec；开不开按范围种类定）；任务附件拷进工作树 |
| `tasks_finish.py` | 闸门和收尾 |
| `tasks_diag.py` | 服务异常诊断：按日期和类型归类日志异常 |
| `tasks_cloud.py` | 云端执行 |

## 其余模块和文件

| 文件 | 管什么 |
|---|---|
| `actor.py` | 发起人认定、任务可见与操控的唯一入口 |
| `actions.py` | 动作 |
| `agent_updates.py` | Agent 版本检测、更新闭环（自测过了才换）和自检 |
| `agents.py` | 智能体适配层（钩子入口、启动参数）；不可用原因的来源 |
| `acp.py` | ACP v1 stdio JSON-RPC 客户端内核 |
| `config.example.json` | 实例配置样例 |
| `decide.py` | 决策点和影子记录 |
| `delivery.py` | 投递 |
| `deps.json` | 系统依赖和 Agent 装法清单 |
| `devices.py` | 设备租约 |
| `feishu_tasks.py` | 飞书任务同步 |
| `fsio.py` | 实例状态原子写入口；删目录的安全入口（rmdir_under，带归属标记的探针工作区 rmdir_owned，任务工作区 rmdir_tree_under） |
| `gate.py` | 验证闸门 |
| `grants.py` | 读权限申请 |
| `i18n.py` | 中英双语文案、协议词别名和实例语言地基 |
| `keyed.py` | 稳定键内容的规范化代次登记 |
| `members.py` | 成员、线、触发器、权限审批和 token 策略；成员范围文件（TaskScope：已批范围、默认范围；退场时作废） |
| `projects.py` | 项目合并、挪仓库、撤销；projects.json 原子写和按 aliases 幂等对齐 |
| `ops.py` | 智能体请服务办事的操作表 |
| `outbox.py` | 沙箱发件箱 |
| `perms.py` | 权限请求和超时拒绝 |
| `permcaps.py` | 成员权限的中立能力词表、harness 工具映射、真机探针证据编号、权限输入归一和旧工具名兼容翻译；路径名单（权限-读、范围-读）的拆和拼 |
| `present.py` | 回执展示地基 |
| `psecrets.py` | 项目密钥单文件存储（0600/0700）、加盐指纹、并/撤项目的迁移、失败关闭和体检 |
| `resources.py` | 按资源放行 |
| `replay.py` | 渠道事件形状的脱敏录制、导出检查和离线回放入口 |
| `retro.py` | 复盘数据 |
| `review.py` | PR 自动评审 |
| `rules_size.py` | 规则文件拼法和字节核对；守则模板渲染和换语言（`render_rules`，scaffold 和服务共用） |
| `scheduler.py` | 定时任务；看门狗（没心跳时提醒主人） |
| `skillhub.py` | SkillHub 登记、哈希、挂载和完整性 |
| `scrub.py` | 议题草稿脱敏的兜底：私人路径、ID、密钥类的串换成记号或打码 |
| `setupjournal.py` | 换入日志和回滚事务记录 |
| `sysreq.py` | 安装和升级前的系统前提检查 |
| `team.py` | 方案、看板、停工和派活闸门 |
| `tr.py` | 人可见文案按实例语言翻译的唯一实现 |
| `tz.py` | 实例时区入口 |
| `updates.py` | 查更新、装更新；Yonty Bot 自己的新版提醒和补丁版自动升 |
| `upgrade.py` | `/upgrade` 升级单元和回滚 |
| `webhook.py` | 外部事件入口和盯着的工作 |
| `wecom_gateway.mjs` | 企业微信长连接网关 |
| `wfpath.py` | 工作流安全读取、形状归一和 dir_fd 原子写助手；隐私钩子按路径规则的判定、通道命令的认法、行末 heredoc 正文的判法（钩子和失败回执的服务注共用）；公开发帖私人信息的判法和按类别换通用写法（发帖钩子和建合并请求共用）；家目录下凭据的唯一清单（`CREDENTIAL_HOME_NAMES`、`cred_hit`） |

## 子目录

| 目录 | 放什么 |
|---|---|
| `channels/` | 渠道登记表、中立模型、能力表、渠道对象（收不收、会话键、主人身份、@ 的写法、回复、往来源会话发、私聊主人、“在想”的做法、附件落盘：飞书下载、含被引用的那一条，企微退成文字说明）、假 IM 和假传输；渠道声明的常驻线程、不在服务里的提醒；`feishu_gateway/` 放共享飞书网关源码、包说明、锁版本依赖和离线协议测试 |
| `platforms/` | 代码平台登记表、中立模型、能力表和 GitHub / Codeup 适配器；合并请求、评审事件、webhook 验签和云端克隆的平台形状在这里 |
| `docs-agent/` | 给智能体读的产品说明和主题篇；`en/` 是各篇的英文版（同名文件，英文实例读，缺了退回中文原件） |
| `texts/` | 按模块一个 JSON 词表文件：中英对照，i18n.py 载入时合并进 TEXT，键重报错 |
| `docs-agent/recipes/` | 主控的个人场景菜谱：默认分工、Gmail 摘要、邮件提醒、X 提及、Cloudflare 扫密钥、PR 摘要；每页写照顺序敲哪几条命令和怎么收掉 |
| `hooks/` | 护栏钩子，见下一节 |
| `roles/` | 角色模板，不含项目经理；`en/` 是各份的英文版（同名文件，scaffold 按实例语言装进实例） |
| `rules/` | 守则模板；`scaffold.py` 拼成实例守则，随版本进 release 供服务换语言时重写守则；`en/` 是各份的英文版（同名文件） |
| `workflows/` | 内置项目工作流“版本负责人”；它下面的 `en/SKILL.md` 是英文版 |

## hooks/ 下的钩子

| 文件 | 拦什么 |
|---|---|
| `agent_hook.py` | 别家智能体的总钩子 |
| `agy_hook.sh`、`devin_hook.sh` | agy、Devin 钩子的兜底外壳 |
| `hook_failclosed.py` | 护栏入口的失败关闭兜底；各钩子剥 heredoc 正文的入口 |
| `hook_supervisor.py`、`wire_check.py` | 外壳监管进程和外壳校验 |
| `pi_guard.mjs` | Pi 护栏扩展 |
| `command_guard.py` | 按 `command_guard` 限制 Bash 命令 |
| `device_guard.py` | 设备命令红线、身份和租约 |
| `git_guard.py` | git 和 gh 能做什么 |
| `irreversible_gate.py` | 有未取指令时先停不可逆命令 |
| `lark_identity.py` | 按发信人限制 lark-cli 身份 |
| `wecom_guard.py` | 按发信人限制 wecom-cli |
| `mcp_guard.py` | MCP 工具只给主人本人会话 |
| `private_guard.py` | 私密资料读取和全库搜索边界 |
| `scope_guard.py` | 一次运行的“范围-工具”边界；带范围的写边界；凭据护栏（结构化工具硬拦，Bash 尽力拦） |
| `task_inbox.py` | 任务收件箱未取条目的提示 |
| `git/fcb-githook` | pre-push 分发、分支和密钥检查 |
| `git/fcb-forward` | 其余 git 钩子转发 |

规则：

- 加、删、改名文件后更新本表。根目录 `AGENTS.md` 只在层次或规矩变了时改。
- 模块细节写它自己的 Input/Output/Pos 文件头，不在这里按任务累积。
- 拆出模块和实例状态写法见根目录 `AGENTS.md`。
- 核对规则文件、换不换智能体的入口登记在 `tests/test_rules_layers.py` 的 `AGENT_ENTRIES`。
- 本表不超过 8KB，每个文件一行。
