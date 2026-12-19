# 对比：从聊天派活到验证合并请求

[English](en/comparison.md) | 中文

> 6.5.0 · 2026-12-20 · 维护：Yonty Bot contributors

下面只比较 2026-11-25 读过的 README 和公开说明；README 没写不等于项目没有。选型前请读对方最新文档并自行验证。相关项目入口：

- [cc-connect](https://github.com/chenhg5/cc-connect)：多智能体、多聊天平台、网页后台方向。
- [emdash](https://github.com/generalaction/emdash)：桌面工作台方向。
- [lark-coding-agent-bridge](https://github.com/zarazhangrui/lark-coding-agent-bridge)：一条命令加扫码的飞书桥接，带用户、群和管理员名单。
- [wardendeck](https://github.com/bocoboho/wardendeck)：逐次审批工具调用和审计记录。
- [orcha](https://github.com/Ink-dark/orcha)、[cc-lark](https://github.com/yixin-1024/feishu-claude-code)：多智能体分工或换厂商模型复核方向。

## 维度对照

| 维度 | Yonty Bot | cc-connect | lark-coding-agent-bridge | wardendeck | emdash | orcha / cc-lark |
|---|---|---|---|---|---|---|
| 主要目标 | 聊天派活 -> 独立分支执行 -> 服务复跑验证 -> 草稿合并请求 | 多聊天平台接多种智能体 | 快速接飞书与 Claude Code | 工具调用审批与审计 | 桌面智能体工作台 | 多智能体 / 飞书接 Claude |
| 聊天渠道 | 飞书/Lark、企业微信 | README 写多种 | 飞书/Lark | 非聊天桥接 | 桌面 | 飞书/Lark |
| 智能体 | Claude Code、agy、Devin、Pi、ZCode | README 写多种 | Claude Code | n/a | README 写多种 | 多智能体 / Claude |
| 服务复跑你定的验证命令 | 是（失败关闭，可返工、升档、BLOCKED） | README 未写 | README 未写 | n/a | README 未写 | README 未写 |
| 一件事一个独立分支与草稿 PR | 是，一个版本一个负责人一个草稿 PR | README 未写 | README 未写 | n/a | README 未写 | README 未写 |
| 同事改动要主人批、批后按同事权限 | 是，默认 24 小时作废，可配范围 | README 未写 | 依赖 wardendeck 逐次审批 | 逐次审批和审计 | README 未写 | README 未写 |
| 身份只看 IM 发送人 ID | 是 | README 未写 | 按飞书账号 | n/a | n/a | README 未写 |
| 多引擎同一套护栏和沙箱 | 是（进程内、失败关闭） | README 未写 | 否（Claude Code） | 工具层 | README 未写 | README 未写 |
| 自托管 / 许可 | 自托管，MIT | 自托管 | 自托管 | 自托管 | 桌面应用 | 自托管 |

## 适合谁

- **Yonty Bot**：你要的是从聊天派活到验证的闭环：项目主负责人拆活，负责人独立分支干活，服务复跑验证命令，过了才 PASS，交回草稿 PR；同事能动代码但必须先经你批。
- **cc-connect、emdash、orcha 等**：你更看重多平台、桌面工作台或多智能体编排，且自己愿意补齐验证闸门和审批边界。
- **wardendeck**：你只需要工具调用逐次审批和审计层。
- **lark-coding-agent-bridge**：你想要最轻的飞书接 Claude Code。

## Yonty Bot 不覆盖的

- 没有网页管理后台，操作都在聊天里。
- 只支持飞书/Lark 和企业微信，不支持 Slack、Telegram。
- 普通聊天和任务不在沙箱里，网络不隔离；带范围的任务和 ZCode 任务进沙箱。
- 没写验证命令的任务服务不复核；只读角色没有提交时不跑验证。
- Mac 未实测，Windows 和 Alpine 不支持；Codex 还没实现。
- 完整边界见 [boundary.md](boundary.md)，功能图见 [assets/diagrams/layers.zh.webp](assets/diagrams/layers.zh.webp)。
