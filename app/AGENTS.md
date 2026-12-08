# app/ · 目录说明（L2）

> 5.0.3 · 2026-12-07 · 维护：Yonty Bot contributors

`app/` 放运行代码和实例模板：服务、任务、钩子护栏、守则和角色模板、给智能体读的产品说明。根目录 [AGENTS.md](../AGENTS.md) 的 `app/` 一行只写层次和规矩，每个文件管什么列在本表；分几层、每层管什么见 [docs/architecture.md](../docs/architecture.md) 第 1 节。

## 两个主模块和从它们拆出去的

| 文件 | 管什么 |
|---|---|
| `bridge.py` | 配置、状态和入口 |
| `bridge_channels.py` | 飞书企微收发 |
| `bridge_turns.py` | 聊天一轮 |
| `bridge_marks.py` | 命令记录和身份套接字 |
| `bridge_commands.py` | 人发的命令和派活 |
| `bridge_watch.py` | 后台定时看的事 |
| `bridge_routing.py` | 路由和成员直达 |
| `bridge_relay.py` | 任务回报交成员的上级（送不到才交主控） |
| `bridge_ambient.py` | 旁听 |
| `bridge_perms.py` | 权限请求的执行器；飞书卡片的发和收、统一排按钮 `btn_rows` |
| `bridge_menu.py` | 飞书自定义菜单点击回的卡片和“对话”按钮 |
| `tasks.py` | 任务的数据、状态机、存储和命令行 |
| `tasks_quota.py` | 花费额度 |
| `tasks_team.py` | 负责人和档案 |
| `tasks_run.py` | 后台运行 |
| `tasks_box.py` | 沙箱 |
| `tasks_finish.py` | 闸门和收尾 |
| `tasks_cloud.py` | 云端执行 |

## 其余模块和文件

| 文件 | 管什么 |
|---|---|
| `actions.py` | 动作 |
| `agent_updates.py` | 底层 Agent 程序的版本检测、`/agents update` 一键更新、更新后自检，自检不过暂停派活 |
| `agents.py` | 智能体适配层；“这家用不了、怎么办”的来源（`login_cmd`、`how_to`、`refusal`） |
| `config.example.json` | 实例配置样例，字段见 [docs/config.md](../docs/config.md) |
| `decide.py` | 决策点和影子记录 |
| `delivery.py` | 投递 |
| `deps.json` | 系统依赖清单；带 `agent` 的项还登记 Agent 程序的装法 `install`。见 [docs/config.md](../docs/config.md) |
| `devices.py` | 设备租约 |
| `feishu_tasks.py` | 飞书任务同步 |
| `fsio.py` | 实例状态原子写的唯一入口（`write`、`create`、`read`、`patch_json`，不跟软链接）；细节见文件头 |
| `gate.py` | 验证闸门怎么跑 |
| `grants.py` | 读权限申请：主人批了服务替智能体读 |
| `i18n.py` | 中英双语文案、协议词别名和实例语言的地基；哪些模块已接入见文件头 |
| `keyed.py` | 稳定键内容的规范化代次登记 |
| `members.py` | 成员、线、触发器、成员权限审批和 token 策略；成员档案、项目主负责人、临时成员 |
| `ops.py` | 操作表：智能体请服务办事的命令，字段、帮助和 JSON 回执都从它出 |
| `outbox.py` | 沙箱的发件箱 |
| `pack.py` | 模式包 yonty.pack/v1 的安全读取、校验、答案解析和只读启用计划 |
| `perms.py` | 权限请求：允许一次、总是允许、拒绝，超时自动拒绝并挂起 |
| `present.py` | 给人看的回执展示地基：状态词、实例时区时间、时长、路径短写、详情折叠、批准和拒绝命令的唯一拼法 |
| `resources.py` | 按资源放行 |
| `retro.py` | 复盘数据 |
| `review.py` | PR 自动评审：挑 GitHub 合并请求事件、起评审成员的一轮、评完用登记过的动作贴评论 |
| `rules_size.py` | 规则文件的拼法和字节核对，只有这一处 |
| `scheduler.py` | 定时任务 |
| `skillhub.py` | SkillHub 的登记、哈希、挂载、完整性和提示清单 |
| `setupjournal.py` | 换入日志：向导把生成的文件换进实例前写在实例里的事务记录，每换一条记一笔；`recover()` 按它只用 rename 回滚，向导、`scaffold.py` 拿到实例锁之后先调，服务单元起 bridge 之前经 `scripts/recover_install.py`（ExecStartPre）也调；没还原干净时日志留着，bridge 启动后 `leftover_lines()` 只读它，/status 和启动后给主人的第一条消息说清哪些文件可能是新旧混的、怎么办 |
| `team.py` | 方案、看板、停工、派活闸门：一个版本一个负责人 |
| `tz.py` | 实例时区的唯一入口：配置优先，其次系统时区，最后 UTC |
| `updates.py` | 查更新、装更新 |
| `upgrade.py` | `/upgrade` 起的升级单元，新服务起不来就回滚 |
| `webhook.py` | 外部事件入口和盯着的工作 |
| `wecom_gateway.mjs` | 企业微信长连接网关，`bridge_channels.py` 起的子进程 |
| `wfpath.py` | 工作流正文的安全读取入口、workflow 形状归一、私密/凭据/系统目录判断、正则护栏配置校验、dir_fd 原子写和安全删除助手；细节和谁用它见文件头 |

## 子目录

| 目录 | 放什么 |
|---|---|
| `docs-agent/` | 给智能体读的产品说明：`准则.md` 每个会话都带，`总览.md` 只有聊天会话带，`主控.md` 是主控守则瘦身后挪出来的细则（不进成员的主题清单），其余主题篇（含 `版本负责人.md`、`项目.md`、可选读的 `项目负责人参考.md`）用 `tasks.py docs 主题` 读，每篇首部的 `> 一句话` 就是主题清单上的说明 |
| `hooks/` | 护栏钩子，见下一节 |
| `roles/` | 角色模板，不含项目经理：5.0 起项目由主负责人成员带 |
| `rules/` | 守则模板：`base.md` 是主控守则，`channel-wecom.md` 是企微渠道那一节，`persona-*.md` 是人设，`style-*.md` 是说话风格；`scaffold.py` 拼成实例的守则 |
| `workflows/` | 内置的项目工作流“版本负责人”，可用 `team.workflow` 换成用户自己的 skill，见 [docs/workflow.md](../docs/workflow.md) |
| `packs/` | 模式包样例：`default-division`、`pr-morning-summary`、`software-factory`、`gmail-summary`，格式规范见 [docs/packs.md](../docs/packs.md)。不进实例（scaffold 只带显式清单里的文件） |

## hooks/ 下的钩子

| 文件 | 拦什么 |
|---|---|
| `agent_hook.py` | 别家智能体的总钩子：把实例 `claude-settings.json` 里的护栏原样跑一遍 |
| `agy_hook.sh`、`devin_hook.sh` | agy、Devin 钩子的兜底外壳 |
| `hook_failclosed.py` | 各护栏入口共用的失败关闭兜底：未捕获异常写清原因并 exit 2 |
| `hook_supervisor.py`、`wire_check.py` | 外壳的监管进程和外壳校验 |
| `pi_guard.mjs` | Pi 的护栏扩展 |
| `command_guard.py` | 按 `config.json` 的 `command_guard` 规则，限制哪些会话能跑某类 Bash 命令 |
| `device_guard.py` | 设备命令的红线、身份和独占租约 |
| `git_guard.py` | 限制 git 和 gh 能做什么 |
| `irreversible_gate.py` | 任务还有没取的指令时，不可逆的命令（推标签、推发布分支、建 Release、发包之类）先停 |
| `lark_identity.py` | 按发消息的人限制 lark-cli 的身份 |
| `wecom_guard.py` | 按发消息的人限制 wecom-cli（企业微信 CLI） |
| `mcp_guard.py` | MCP 工具只给主人本人触发的会话用 |
| `private_guard.py` | 除了“主人私聊”，挡住私密资料的读取，并让知识库全库搜索自动跳过私密目录 |
| `scope_guard.py` | 定时任务和带权限的成员的一次运行只能用“范围-工具”里列的工具 |
| `task_inbox.py` | 任务收件箱有没取的条目时，提示主会话“有新指令 iN”，不附正文 |
| `git/fcb-githook` | git 钩子分发器：pre-push 时非主人会话推不了非 `bot/` 分支，新推的内容里有密钥就拒 |
| `git/fcb-forward` | pre-push 以外的 git 钩子只转发给仓库原来的钩子 |

规则：

- 加、删、改名文件后更新本表。根目录 `AGENTS.md` 的 `app/` 一行只在层次或规矩变了时才改，加一个模块不改它。
- 每个模块更细的说明（输入、输出、放在哪一层）在它自己的文件头，新代码文件头照旧写 Input、Output、Pos。
- 拆出去的模块怎么写、实例状态怎么写，规矩在根目录 `AGENTS.md`。
- 开工前核对规则文件、换不换智能体，只问 `tasks.py` 文件头“规则文件和换家”一节列的入口，并在 `AGENT_ENTRIES`（`tests/test_rules_layers.py`）登记，结构测试不认没登记的。
- 本表不超过 8KB，每个文件一行只写放什么；做法、来历和细节写进文件头（L3）或 docs/，不在这里按任务累积。
