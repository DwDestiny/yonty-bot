# Yonty Bot 文档索引

> 6.13.0 · 2026-12-28 · 维护：Yonty Bot contributors

**English, in short:** this is the index of the Yonty Bot docs, grouped into five kinds: getting started, use cases, how it works, reference, and troubleshooting. Fourteen docs have English versions under `en/` with the same filenames: quickstart, setup, usage, troubleshooting, members, schedules, wecom, feishu-menu, architecture, tasks, boundary, faq, comparison and proto; start with [en/quickstart.md](en/quickstart.md). The remaining reference pages are written in Chinese. The English entry point is the [English README](../README.md).

先看哪一类：第一次用，从“上手”开始；想知道能拿它干什么，看“场景”；想知道它为什么这样设计，看“原理”；查字段、命令、版本和协作规矩，看“参考”；出了问题看“排障”。

## 上手

| 文档 | 一句话 |
|---|---|
| [quickstart.md](quickstart.md) | 从零搭起一个实例，指定项目主负责人，跑通第一个后台任务 |
| [faq.md](faq.md) | 常见问题：演示、安装、验证闸门、费用、安全边界、英文文档（[English](en/faq.md)） |
| [setup.md](setup.md) | 安装：上手向导、跑在服务器还是本机、飞书应用、后台配置、系统依赖 |
| [guide.md](guide.md) | 搭建指南，给帮你安装的智能体看，含各版本升级说明 |

## 场景

| 文档 | 一句话 |
|---|---|
| [usage.md](usage.md) | 日常怎么用：私聊、群聊、派活、看进度 |
| [members.md](members.md) | 成员、线和触发器（4.0）：一直要做的事交给有名字的成员，权限、会话、token 怎么定；成员的名字、默认名字和改名 |
| [tasks.md](tasks.md) | 长任务：流程、命令、编号、权限、额度、团队与资源 |
| [schedules.md](schedules.md) | 定时任务：怎么建、时间表、探针、权限范围、怎么看和停 |
| [workflow.md](workflow.md) | 项目工作流：按项目开闸门、内置“版本负责人”、换成自己的 skill、方案形状和保留检查 |
| [wecom.md](wecom.md) | 企业微信渠道怎么接 |
| [feishu-menu.md](feishu-menu.md) | 飞书菜单和卡片（5.0）：开发者后台配菜单、订阅事件，点菜单回成员、项目、待办、任务、更多五张卡片，成员卡片的“对话”按钮 |
| [webhook.md](webhook.md) | 外部事件和盯着的工作：配来源和密钥、三种验法、公网地址、Cloudflare Worker 转发、安全边界 |

## 原理

| 文档 | 一句话 |
|---|---|
| [architecture.md](architecture.md) | 分层、团队（一件事一个负责人）、消息路由、决策点、路线 |
| [boundary.md](boundary.md) | 人设、身份、私密资料，守则、权限和钩子三层防线 |
| [cache.md](cache.md) | 缓存的原理、验证、排查和花费预期 |

## 参考

| 文档 | 一句话 |
|---|---|
| [config.md](config.md) | `config.json` 的全部字段，以及常驻提示词（`prompts/`）、`state/runtime.json`、依赖清单 `app/deps.json`、Agent 程序的版本和更新 |
| [proto.md](proto.md) | 开放控制协议 `yonty-bot proto`（YCP v1）：进程模型与 Attach/`--standalone`、生命周期与无损切流、错误码、13 个 `bot.*` 方法、8 类事件、策略护栏、审批双通道、脱敏配置和参考客户端（[English](en/proto.md)） |
| [comparison.md](comparison.md) | 与同类项目的维度对照、适合谁、不覆盖什么（[English](en/comparison.md)） |
| [releasing.md](releasing.md) | 发版流程和发布说明的写法 |
| [ci.md](ci.md) | CI 怎么跑：每次必跑全量，测试分片在 GitHub 自带机器并行跑，外加页面检查和外部合并请求验法 |
| [CHANGELOG.md](../CHANGELOG.md) | 5.x–6.x 每个版本改了什么；更早的历史见 [archive/CHANGELOG-1x-4x.md](archive/CHANGELOG-1x-4x.md) |
| [archive/CHANGELOG-1x-4x.md](archive/CHANGELOG-1x-4x.md) | 1.x–4.x 更新日志只读归档 |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | 怎么提议题、改代码、提合并请求 |
| [SECURITY.md](../SECURITY.md) | 发现安全问题怎么报 |
| [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md) | 社区行为准则 |
| [AGENTS.md](AGENTS.md) | 本目录的成员清单和维护规则（给智能体看） |
| [plan-multirepo.md](plan-multirepo.md) | 一个项目挂多个仓库方案（5.6 已实现）：合并项目、挪仓库、拆回、撤项目 |
| [archive/plan-2.0.md](archive/plan-2.0.md) | 2.0 方案归档（已实现）；原路径 `plan-2.0.md` 是跳转页 |
| [archive/plan-5.0.md](archive/plan-5.0.md) | 5.0 实施规格归档（已实现）：主控只协调、项目主负责人、直达通道、飞书菜单、Devin、自动评审 |
| [archive/plan-protocol.md](archive/plan-protocol.md) | 结构化调用方案归档（3.23–3.27 已实现）；原路径 `plan-protocol.md` 是跳转页 |
| [assets/README.md](assets/README.md) | 图片、示意图和源文件放哪里、大小限制、图注规矩 |

## 排障

| 文档 | 一句话 |
|---|---|
| [troubleshooting.md](troubleshooting.md) | 按现象查原因：收不到消息、不回复、任务卡住、缓存不命中、外部事件被拒、缺系统依赖 |

规则：现行文档不移动（测试和外链指着它们）；新增、改名、删除文件后更新本页和 [AGENTS.md](AGENTS.md)。
