# app/ · 目录说明（L2）

> 5.0.3 · 2026-12-07 · 维护：Yonty Bot contributors

`app/` 放运行代码和实例模板：服务、任务、钩子护栏、守则和角色模板、给智能体读的产品说明。根目录 [AGENTS.md](../AGENTS.md) 的 `app/` 一行只写层次和规矩，每个文件管什么列在本表。分几层、每层管什么见 [docs/architecture.md](../docs/architecture.md) 第 1 节。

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

`bridge_*.py`、`tasks_*.py` 是从两个主模块按功能拆出去的，只放代码。拆法的规矩见根目录 `AGENTS.md` 的 `app/` 一行。

## 其余模块和文件

| 文件 | 管什么 |
|---|---|
| `actions.py` | 动作 |
| `agent_updates.py` | 底层 Agent 程序的版本检测、`/agents update` 一键更新、更新后自检、自检不过暂停派活，记在 `state/agents-versions.json`，5.0 |
| `agents.py` | 智能体适配层；每家登记登录命令 `login_cmd`，`agents.how_to` 是“没装 / 没登录怎么办”的唯一来源，`agents.refusal` 把原因和它接成一句 |
| `config.example.json` | 实例配置样例，字段见 [docs/config.md](../docs/config.md) |
| `decide.py` | 决策点和影子记录 |
| `delivery.py` | 投递 |
| `deps.json` | 系统依赖清单，启动、`/status`、`/upgrade` 按它查；带 `agent` 的项还按家登记 Agent 程序的装法 `install`，回执里的“怎么办”从它取 |
| `devices.py` | 设备租约 |
| `feishu_tasks.py` | 飞书任务同步 |
| `fsio.py` | 实例状态原子写的唯一入口：随机临时名加 O_EXCL，不跟软链接；`write` 的 `mode` 给密钥文件 0600；`create` 独占新建、`read` 读也都不跟软链接 |
| `gate.py` | 验证闸门怎么跑 |
| `grants.py` | 读权限申请：主人批了服务替智能体读 |
| `i18n.py` | 中英双语文案、协议词别名和实例语言的地基，智能体自动发现与模型清单文案、成员权限生效回执、动作和设备的范围拒绝提示已接入 |
| `keyed.py` | 稳定键内容的规范化代次登记 |
| `members.py` | 成员、线、触发器、成员权限审批和 token 策略，4.0；成员档案、项目主负责人和 `state/projects.json`、临时成员、5.0 迁移 `migrate5`；`fire` 建任务前核对规则文件，装不下回 `FireRefusal`（带说给主人听的那句）；建成员、改成员、给成员定模型按改完以后的那份档案核对（`rules_input`），装不下或算不出就整条拒绝 |
| `ops.py` | 操作表：智能体请服务办事的命令，字段、帮助和 JSON 回执都从它出 |
| `outbox.py` | 沙箱的发件箱 |
| `pack.py` | 模式包 yonty.pack/v1 的安全读取、校验、答案解析和只读启用计划 |
| `perms.py` | 权限请求：允许一次、总是允许、拒绝，超时自动拒绝并挂起，4.1 |
| `present.py` | 给人看的回执展示地基：状态词、实例时区时间、时长、路径短写、详情折叠、批准和拒绝命令的唯一拼法 |
| `resources.py` | 按资源放行 |
| `retro.py` | 复盘数据 |
| `review.py` | PR 自动评审：挑 GitHub 合并请求事件、起评审成员的一轮、评完用登记过的动作贴评论，5.0 |
| `rules_size.py` | 规则文件的拼法和字节核对，只有这一处：主控聊天、成员和任务各怎么拼，守则的开头和第一节不动、硬规矩的节紧随其后；每家的上限和文件头在适配器类的 `rules_max` / `rules_head` 上；换智能体、派活、触发器、每轮开工、启动体检都经 `tasks.rules_fit` 来调它，agy 写盘前、`/status` 和 `scaffold.py` 直接调它，5.0 |
| `scheduler.py` | 定时任务 |
| `skillhub.py` | SkillHub 的登记、哈希、挂载、完整性和提示清单 |
| `team.py` | 方案、看板、停工、派活闸门：一个版本一个负责人 |
| `updates.py` | 查更新、装更新 |
| `upgrade.py` | `/upgrade` 起的升级单元，新服务起不来就回滚 |
| `webhook.py` | 外部事件入口和盯着的工作 |
| `wecom_gateway.mjs` | 企业微信长连接网关，`bridge_channels.py` 起的子进程 |
| `wfpath.py` | 工作流正文的安全读取入口、workflow 形状归一、软链接/硬链接和私密/凭据/系统目录判断、正则护栏配置校验，以及逐级 dir_fd 打开、原子写和安全删除助手，`members.py`、`team.py`、`tasks_box.py`、`scaffold.py`、护栏钩子、`skillhub.py`、`pack.py` 共用 |

## 子目录

| 目录 | 放什么 |
|---|---|
| `docs-agent/` | 给智能体读的产品说明：`准则.md` 是系统准则，每个会话都带（主控聊天放在最前，S9）；`总览.md` 只有聊天会话带；`主控.md` 是主控守则瘦身后挪出来的细则（常用命令查表：守则里只留每条一句的命令索引，完整写法和参数在这里；另有命令写法、任务回报收尾、同事派活），不进成员的主题清单；其余（含 `版本负责人.md`、`项目.md`、可选读的 `项目负责人参考.md`）用 `tasks.py docs 主题` 读，成员和任务会话的提示里带主题清单，每篇首部的 `> 一句话` 就是清单上的说明 |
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
- 开工前核对规则文件装不装得下，只经 `tasks.rules_fit(agent, 开工时实际用的那一份数据)`；改成员的入口给改完以后的那份成员记录（`members.rules_input`），任务和成员的开工输入只从 `tasks.task_rules_input` 取，核对和开工读同一份。换不换家只问 `tasks.may_switch_agent`（#163 的权限范围规矩和它合成这一个入口）：带权限范围的任务不跨智能体（只认任务记录上的 `box_scope`，只为搭沙箱写的不算；换成同一家不算换家）；系统要换、可这家是有人为这件任务点的（任务上记着 `agent_auto=False`，或升级前的老任务主人给这家定过模型）也不换；成员档案带出来的、按缺省链解析出来的、没写来源的都算系统选的，照交接链走。交接、额度挪、/model（下一家是有人点的）、开工时按缺省解析、建任务都先问它。没有已批权限范围的成员，档案里写的智能体只是偏好（`members.bound_agent_req` 不把档案里的 `agent` 合成点名）：它装不下规则文件时派活、触发器照换别家，回执写明换了谁、为什么；只有派活块里点名的、`/model` 换过的、带已批范围的才拒绝。派活没成撤掉这次新建的临时成员（`bridge_commands.FreshMembers`）；老定时任务（`scheduler.py` 的 `fire`）建任务前也先问 `tasks.launch_refusal`，装不下回 `FireRefusal`、记“触发器没开工”（`members.fire_refused`，触发器没开工的决策和回执都从它出）。新加会换智能体或用某家开工的函数：先让它调这个函数（数据给开工时真用的那份，别一项项拼字段），再到入口登记表（`tests/test_rules_layers.py` 的 `AGENT_ENTRIES`）登记一行；结构测试不认没登记的。
