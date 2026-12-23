# 常见问题

[English](en/faq.md) | 中文

> 6.6.0 · 2026-12-20 · 维护：Yonty Bot contributors

## 上手

**30 秒不装环境能看什么？** 在仓库根目录跑 `python3 scripts/demo.py --auto --fast`。它建一个临时实例，用假 IM 和确定性智能体桩驱动真实的路由、任务记录、审批闸门和复跑验证闸门；不需要 API Key、IM 凭据或网络，退出自动清理。交互式看完整过程去掉 `--auto --fast`。

**怎么安装？** 先跑 `python3 scripts/setup.py` 生成实例并按向导打印的命令装服务。新 Linux 服务器可以用 `curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash`（或在已克隆的仓库里运行 `bash install.sh`）：脚本校验 Python 3.9+ 和 git，克隆或更新源码后启动交互式 `scripts/setup.py` 向导，`--demo` 可直接跑 30 秒本地演示。也可以 `pip install -e .` 使用 `yonty-bot` CLI，或按 [docker/docker-compose.yml](../docker/docker-compose.yml) 在仓库根运行 `docker compose -f docker/docker-compose.yml up`；镜像默认 `CMD` 跑安全的四场景演示（`cli.py demo --auto`），生产自托管时按 compose 注释挂载仓库外实例目录（默认 `~/work/mybot`，可设 `YONTY_INSTANCE_DIR=~/work/mybot`）并覆盖 `command` 启动 `bridge.py`（见 [README](../README.md)）。完整步骤和验收见 [quickstart.md](quickstart.md)。

**支持哪些聊天渠道？** 飞书/Lark 和企业微信，可以同时接；两者共用一份守则和成员。Slack、Telegram 不支持。

**支持哪些编程智能体？** Claude Code、Antigravity（agy）、Devin、Pi、ZCode。默认主线是 Claude Code；ZCode 默认关闭，启动器要自己提供。Codex 还没实现。见 [config.md](config.md)。

**怎么直接和某个成员说话？** 用 `/talk 成员名`，`/back` 回主控；也可以在私聊里以 `成员名：` 或 `@成员名` 开头。见 [usage.md](usage.md)。

## 验证与任务

**“说做完不算数”具体做什么？** 派活时写了验证命令的任务，任务说做完后，服务在工作树里再跑一遍这条命令。失败就把输出作为下一轮提示退回同一个任务返工，默认最多 2 次；还是失败就换更强的模型，不能换就写 BLOCKED。没写验证命令的任务，结论写“没定验证命令，服务没复核”。见 [tasks.md](tasks.md) 和 [gate 图](assets/diagrams/gate.zh.webp)。

**为什么先看到草稿合并请求，结论还没出？** 默认的 Claude 任务先推分支、建草稿合并请求，之后服务才复跑验证；Claude 云端任务和 ZCode 任务反过来，验证过了才由服务建草稿。看到草稿不代表验证过了，要看结论。建草稿支持 GitHub 和阿里云 Codeup，其他平台给分支名。

**一个版本为什么只有一个合并请求？** 项目主负责人定版本、拆活、验收；一个版本一个方案、一个负责人、一个草稿合并请求。只有独立检查、换机器换工具的块和评审才另开任务，见 [tasks.md](tasks.md) §1。

**任务和成员是什么关系？** 成员是常驻的智能体，有档案、权限和上级；项目第一个成员是项目主负责人。会话可以换，成员和档案不换；`/talk` 找的是成员，不是某个会话。见 [members.md](members.md)。

## 费用与数据

**要自己的订阅吗？** 要。Yonty Bot 免费、MIT 许可，但它驱动本机已登录的编程智能体 CLI，用的是你的 Claude 或其他厂商账号与额度。可选判断接口默认 `rules` 本机后端，不联网不花钱。见 [config.md](config.md) 和 README 的“费用和订阅”。

**配置和聊天记录放哪里？** 全部在实例目录（默认在仓库外），不进 Git；仓库里不放真实用户名、群/用户 ID、凭据和私人路径，测试会扫描。见 [boundary.md](boundary.md)。

**安全边界是什么？** 身份只看飞书、企业微信给的发送人 ID；同事改代码要主人批；钩子按命令文字硬拦并失败关闭；普通聊天和任务不在沙箱里，带范围的任务和 ZCode 任务进沙箱，网络不隔离。拦得住和拦不住的都写在 [boundary.md](boundary.md) 和 [boundary 图](assets/diagrams/boundary.zh.webp) 里。

**能在 Mac 或 Windows 上跑吗？** 推荐有 systemd 的 Linux 服务器（支持 Debian 12/13、Ubuntu 22.04/24.04、Rocky Linux 9、最新 Fedora）。Mac 能试但未实测，部分功能（服务报警、`/upgrade`）依赖 systemd；Windows 和 Alpine 不支持。

## 文档与贡献

**英文文档有哪些？** `docs/en/` 有 quickstart、setup、usage、troubleshooting、members、schedules、wecom、feishu-menu、architecture、tasks、boundary、faq、comparison、proto；其余参考以中文为主。入口见 [README](../README.md) 和 [文档索引](README.md)。

**发现安全漏洞怎么报？** 按 [SECURITY.md](../SECURITY.md) 私下报告，不要公开开 issue。

**怎么参与？** 见 [CONTRIBUTING.md](../CONTRIBUTING.md)；改代码前看 [AGENTS.md](../AGENTS.md) 和验证 skill。
