# docs/ · 目录说明（L2）

> 6.10.0 · 2026-12-24 · 维护：Yonty Bot contributors

`docs/` 放给人和智能体读的说明：上手、场景、原理、参考、排障，以及方案和素材。入口是 [README.md](README.md)，按这五类列全部文档。现行文档写的是当前版本的事实；方案文档写下一版要做什么，实现后把结论并进现行文档，再移到 `archive/`。现行文档的路径不动（测试和外链指着它们）。

| 文件 | 放什么 | 类别 |
|---|---|---|
| `README.md` | 文档索引：五类分类，每篇一句话 | 入口 |
| `quickstart.md` | 命令行上手向导、非交互答案、首次验收 | 现行 |
| `faq.md` | 常见问题：演示、安装、验证闸门、费用、安全边界、英文文档 | 现行 |
| `usage.md` | 日常使用和场景 | 现行 |
| `troubleshooting.md` | 按现象排障 | 现行 |
| `comparison.md` | 与同类项目的维度对照、适合谁、不覆盖什么 | 现行 |
| `releasing.md` | 发版流程和发布说明写法 | 现行 |
| `ci.md` | CI：每次必跑全量，测试分片在 GitHub 自带机器并行跑，外加页面检查和外部合并请求验法 | 现行 |
| `architecture.md` | 分层、团队（一件事一个负责人）、智能体之间的消息、路由、决策点、路线 | 现行 |
| `members.md` | 成员、线、触发器、权限审批、会话和 token 策略、从 3.x 升级（4.0）；成员档案、项目主负责人、临时成员、5.0 升级迁移（第 8 节） | 现行 |
| `tasks.md` | 长任务：流程、命令、编号、权限、存储、额度、团队与资源 | 现行 |
| `schedules.md` | 定时任务：怎么建、时间表、`[下次]`、探针、权限范围、怎么看和停 | 现行 |
| `workflow.md` | 项目负责人的工作流：内置的“版本负责人”管什么、怎么换成自己的 skill、换了以后 bot 仍然管什么 | 现行 |
| `config.md` | `config.json` 的全部字段；`prompts/`、`state/runtime.json`、`app/deps.json`；Agent 程序的版本和更新（`/agents`，5.0） | 现行 |
| `proto.md` | 开放控制协议 `yonty-bot proto`（YCP v1）：进程模型、生命周期、错误码、`bot.*` 方法、事件、策略护栏、脱敏配置和参考客户端 | 现行 |
| `boundary.md` | 人设、身份、私密资料、钩子的三层防线 | 现行 |
| `cache.md` | 缓存的原理、验证、排查和花费预期 | 现行 |
| `guide.md` | 搭建指南，给帮用户安装的智能体看 | 现行 |
| `setup.md` | 安装：上手向导、运行位置、飞书应用、后台配置、系统依赖 | 现行 |
| `wecom.md` | 企业微信渠道 | 现行 |
| `feishu-menu.md` | 飞书菜单和卡片：开发者后台怎么配菜单和订阅事件、各菜单项回什么卡片、“对话”按钮、没配时怎么退化、卡片按钮在手机上怎么排 | 现行 |
| `webhook.md` | 外部事件和盯着的工作：来源和密钥、三种验法、公网地址、Worker 转发、安全边界 | 现行 |
| `en/` | 14 篇英文版，文件名同中文原文：quickstart、setup、usage、troubleshooting、members、schedules、wecom、feishu-menu、architecture、tasks、boundary、faq、comparison、proto；命令、配置键和中文协议词不改写 | 现行 |
| `plan-protocol.md` | 跳转页：结构化调用方案已实现（3.23–3.27），正文在 `archive/plan-protocol.md` | 跳转 |
| `plan-2.0.md` | 跳转页，指向 `archive/plan-2.0.md`，保住旧链接 | 跳转 |
| `plan-multirepo.md` | 方案：一个项目挂多个仓库，合并项目、挪仓库、拆回、撤项目（5.6 已实现） | 方案 |
| `archive/` | 已实现的方案，只读归档。现有：`plan-2.0.md`（2.0 方案：三层智能体、投递、资源放行、定时任务和权限范围；对话原文和真实场景已改成转述）、`plan-protocol.md`（结构化调用：操作表、JSON 回执、交回、读权限申请、删文字解析，3.23–3.27）、`plan-5.0.md`（5.0 实施规格：主控只协调、项目主负责人、直达通道、系统提示分层、飞书菜单、Devin 适配和云端、自动评审、Agent 程序更新）、`CHANGELOG-1x-4x.md`（1.x–4.x 更新日志） | 归档 |
| `assets/` | 图片、示意图、截图、群聊场景，以及它们的记录，成员见 [assets/README.md](assets/README.md) | 素材 |

规则：

- 新增、改名、删除文件后更新本表，再更新根目录 `AGENTS.md` 的 `docs/` 一行。
- 方案文档实现后，把结论并进现行文档，方案文档标“已实现”或删掉，一个事实只留一份。
- 归档文档里不放对话原文、真实场景和真实人名、项目名；写设计和结论。
- 仓库根目录的 `CHANGELOG.md`、`CONTRIBUTING.md`、`SECURITY.md`、`CODE_OF_CONDUCT.md` 不在本目录，在 `README.md` 的“参考”里列出。
