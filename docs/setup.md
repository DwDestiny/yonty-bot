# 安装：上手向导、运行位置、飞书应用、后台配置

[中文](setup.md) | [English](en/setup.md)

> 6.2.0 · 2026-12-18 · 维护：Yonty Bot contributors

## 0. 先跑命令行上手向导

新实例从这条命令开始：

```bash
python3 scripts/setup.py
```

向导依次选语言、检测智能体、选主控、校验飞书或企业微信凭据、调用 `scripts/scaffold.py` 生成实例、做依赖体检，并打印第一句该发什么和三条常用命令。交互输入 secret 不回显；企业微信凭据文件是 `0600`。它只检测智能体登录态，不替你执行任何登录命令；哪一步没过会写原因和修法，修好后只重试那一步。

测试、CI 或无人值守安装用 `python3 scripts/setup.py --answers <json文件>`；带 secret 的答案只收文件或标准输入，不收命令行里的行内 JSON。答案键和示例见 [quickstart.md](quickstart.md) 第 3 节。本文后面各节是向导背后的准备项和排障依据；向导报飞书、依赖或生成错误时回到对应小节处理。

### 向导会拒哪些布局，不防什么

向导防的是两件事：主人自己的实例布局出了意外，和换入中途崩溃不丢数据。重跑向导升级已有实例时，下面这些布局在动任何文件之前就停下，逐条列出是哪个文件、卡在哪一级、指向哪里，实例一个字节不动；修好后重跑同一条命令。

- **软链接**：除了 scaffold 自己建的链接（`current`，和指向 `current/…` 的代码、钩子）和下面「不管」的那几处，实例里有软链接就拒：`config.json`、守则（`rules.md`）、`prompts/`、`actions/`、`roles/` 里的文件和子目录，`logs/`、`inbox/` 里的，凭据文件，`state/` 里向导自己要读写的四个文件（`projects.json`、`runtime.json`、`cross_im_confirmed`、`agents-models.json`），`releases/` 里每个 release 内部的链接。`current` 自己或钩子链接指向别处也算。
- **`releases/` 里多出的条目**：名字不是 scaffold 起的 release 名（`<序号>-<提交>`；没做完的半成品是 `.<序号>-<提交>.<进程号>`），或者名字像 release 却不是目录，比如 `.0009-attacker`、`notes.txt`。
- **硬链接的凭据**：凭据文件还有别的名字指向同一个文件，向导改权限（`0600`）会连实例外的那一份一起改。
- **凭据路径要经过的上级目录是软链接**：写进去的会落到实例外。凭据在实例里就从实例根往下查；自定义到实例外的绝对路径就从 `/` 一路往下查。
- **凭据路径带 `..` 或 `.`**：凭据路径必须是绝对路径，而且任何一段都不能是 `..` 或 `.`（实例里、实例外都算），比如 `missing/../credlink/wecom-credentials.json`。向导照写的路径一级一级查，带 `..` 的查和写的不是同一条路；在 `config.json` 里改成指同一个地方、不带 `..` 和 `.` 的路径后重跑。

**不管哪些**：向导不抄也不写的地方有软链接不影响安装，原样留着——`state/` 里除了上面四个文件和凭据以外的条目，和 `_tmp/`、`node_modules/`、`chat-ws/` 里面的（这几个目录自己是软链接照样拒）。

被打断（断电、进程被杀、终端被关）不用手工修：**再跑一次同一条命令就会自动回滚**，怎么看回滚时说的话见 [quickstart.md](quickstart.md) 的「安装/升级被打断怎么办」。回滚和删除之前，同样先把换入日志里每条路径从实例根一级一级看一遍：哪一级是软链接就整份不动、日志留着、说清卡在哪一级，不会删改实例外的文件和目录；把那一级换成普通文件或目录后重跑。

**不防**：同一个系统用户在向导运行中间改实例目录，比如抢在检查之后把某一级换成软链接、往 `releases/` 里放东西，或者直接改写换入日志。向导查的是开工前和动手前那一刻的布局，不是把目录锁到结束；这类事在 [boundary.md](boundary.md) 第 1.1 节「不防」里是一条“同一个系统用户直接改实例目录”，要防得换系统用户。另外 `scripts/scaffold.py` 自己往实例里写文件时还没有逐级检查（另行在做）：向导这一路是先生成到暂存目录、检查过再换入的，直接跑 `scripts/scaffold.py`（bot 里的 `/upgrade` 也是）不走这层检查，实例里有上面这些布局时先别升级，修好再跑。

## 1. 跑在哪里

| | 服务器（Linux VPS） | 本机（Mac 笔记本） |
|---|---|---|
| 在线 | 常驻。用 systemd 用户服务，加 `loginctl enable-linger` 后不登录也跑 | 合盖或睡眠就收不到消息；醒来后 10 分钟以前的消息直接跳过 |
| 能读什么 | 服务器上的代码仓和知识库 | 本机全部文件，私密面更大，`private.paths` 要填得更全 |
| 服务 | scaffold 生成 `fcb-<目录名>.service` | scaffold 生成 launchd `com.fcb-<目录名>.plist` |
| Linux 依赖 | `systemd-run`、`bwrap` | 没有，也不在依赖清单里 |
| 功能差异 | 全部功能可用 | `/upgrade` 依赖 `systemd-run`，Mac 上不可用；定时任务里带读取范围的要 `bwrap`，Mac 上跑不了 |

推荐服务器。本机适合先试一试。受支持的 Linux 是 Debian 12/13、Ubuntu 22.04/24.04、Rocky Linux 9、Fedora 最新（CI 在这六个官方容器镜像里真装、真升级、起服务自检）；Windows 和 Alpine 不支持。各发行版的 Python、自带 Node 和系统包矩阵见 [quickstart.md](quickstart.md) 第 1 节。

条款：Yonty Bot 是驱动本机官方 CLI（Claude Code、lark-cli、wecom-cli）的连接工具，不抽取、不转发登录令牌。使用者自行遵守所用服务的条款，Anthropic 的条款见 <https://www.anthropic.com/legal/consumer-terms>、<https://code.claude.com/docs/en/legal-and-compliance>。

> **警告**：两种都会长期使用这台机器的 Claude 登录态和额度。用户有“登录态只能在哪些机器上用”的规则时，先对照规则，不符合就停下。

## 2. 飞书应用：复用还是新建

一个机器人服务用一个飞书自建应用。装第二个实例就再建一个应用，不要两个实例共用。

复用已有应用，确认两件事：

1. 你仍是这个应用的开发者，能进开发者后台改配置、发布版本。
2. 没有别的程序在用这个应用收 `im.message.receive_v1`（OpenClaw、Hermes、另一个机器人服务）。同一应用的事件只推给一个接收方，抢到的一方收，另一方静悄悄丢消息。

没有现成的就新建。让 `lark-cli` 一步步带你建：

```bash
lark-cli config init --new
```

建好后登录。开发者后台改权限、改事件、改机器人名字，每一次都要重新发布版本。

```bash
lark-cli auth login
```

这里登的是 lark-cli 用户级的那份配置（建应用、查 ID 用）。实例用的是它自己的一份：向导建完实例后会给出在实例里登录的命令，见第 4 节。

装好后发给同事前，先在开发者后台收窄可用范围。机器人群里 @ 就收、私聊全收，没有发送人名单。

## 3. 开发者后台清单

在 [飞书开发者后台](https://open.feishu.cn/app) 打开你的应用：

1. **添加应用能力 → 机器人**：开启。
2. **权限管理**：加这三个权限：
   - `im:message.p2p_msg:readonly`：收私聊。
   - `im:message.group_at_msg:readonly`：只收群里 @ 机器人的消息。
   - `im:message:send_as_bot`：机器人发消息。
   > **注意**：不要开 `im:message.group_msg`（读取群内所有消息）。开了以后每条群消息都推给机器人，“不 @ 不触发”只能靠代码过滤，白白多收消息。
3. **事件与回调 → 事件配置**：订阅方式选“长连接”，添加事件 `im.message.receive_v1`。
4. **版本管理与发布**：创建版本并发布。企业内部应用通常直接生效；需要管理员审核的先过审核。

`channels.feishu.cards` 默认开。要用卡片按钮和机器人自定义菜单，再订阅两个事件：

- `card.action.trigger`：没订阅或接收进程没起来时，卡片内容退回纯文字，不发按钮。
- `application.bot.menu_v6`：没订阅时服务收不到菜单点击，菜单点不出东西。

菜单的逐项配法见 [feishu-menu.md](feishu-menu.md)。

## 4. 验证消息通道

服务还没启动时先单独验证一次，把“lark-cli 收不到”和“bot 不回复”两个问题分开。

```bash
lark-cli event consume im.message.receive_v1 --as bot
```

看到什么算成功：在飞书里私聊机器人发一句话，终端打印一行 JSON。没看到就按下面排查；看到了按 `Ctrl+C` 结束。

按顺序查：

| 查什么 | 怎么看 |
|---|---|
| 登录态 | 重新跑 `lark-cli auth login` |
| 应用配置 | 机器人能力已开、三项权限已加、订阅方式是长连接、事件是 `im.message.receive_v1` |
| 发布状态 | 改完配置后创建了版本并发布，审核已通过 |
| 占用 | 没有别的程序在用同一个应用收事件 |
| 网络 | 这台机器能访问飞书；走代理的话 `lark-cli` 也走同一个代理 |

### 实例自己的 lark-cli 配置

上手向导把飞书应用配置写进实例目录（`<实例>/state/lark-cli/`，只有本用户能读），服务起 `lark-cli` 时用 `LARKSUITE_CLI_CONFIG_DIR`、`LARKSUITE_CLI_DATA_DIR` 两个环境变量指过去。用户级的 `~/.lark-cli` 向导不读不写，服务也不碰：本机的 `lark-cli` 可以照常给别的程序用。

- 新实例：向导建完实例后，如果实例里还没有主人的用户登录态，会提醒一次，命令带着实例自己的两个变量，照抄执行即可：

  ```bash
  LARKSUITE_CLI_CONFIG_DIR=<实例>/state/lark-cli/config LARKSUITE_CLI_DATA_DIR=<实例>/state/lark-cli/data lark-cli auth login
  ```

- 老实例（升级前应用配置在用户级的 `~/.lark-cli`）：`/upgrade` 不动它。实例里没有自己的配置时，服务起 `lark-cli` 什么都不带，照旧用 lark-cli 的缺省，行为不变。要迁到实例里：重跑 `python3 scripts/setup.py`（实例目录答现有实例，应用密钥留空沿用），向导把应用配置补写进实例，用户级的文件一个字不改；再按上面那条命令在实例里登一次主人用户，然后重启服务。迁完确认收发正常后，用户级的 `~/.lark-cli` 留给别的程序用，不用删。

## 5. 系统依赖

依赖清单在 `app/deps.json`。启动时缺依赖会写日志，`/status` 会列出缺失项；`/upgrade` 前有缺项就不升级。

### 必装

| 依赖 | 什么时候要 | 装法 |
|---|---|---|
| Python 3.9 以上 | 一直 | 系统包管理器或 python.org |
| `git` | 长任务要在独立分支上干 | Debian/Ubuntu：`sudo apt install git`；Rocky/Fedora：`sudo dnf install git`；macOS：`brew install git` |
| `claude` | 主控、成员和任务会话一直用 | `npm install -g @anthropic-ai/claude-code`，装完运行 `claude` 登录 |
| `lark-cli` | 开飞书渠道时 | `npm install -g @larksuite/cli`，装完按第 2 节登录 |
| `bwrap` | Linux；沙箱、定时任务读取范围 | Debian/Ubuntu：`sudo apt install bubblewrap`；Rocky/Fedora：`sudo dnf install bubblewrap` |
| `systemd-run` | Linux；后台任务和 `/upgrade` | systemd 系统自带；容器或精简镜像里没有就换完整系统环境 |

`node` 和 `npm` 不在服务依赖清单里，但 `claude`、`lark-cli` 和企业微信网关要经它们安装或运行。三样都装时直接用 Node 22 或更新的；各发行版的 Node.js 22/npm 命令见 [quickstart.md](quickstart.md) 的支持矩阵。

### 可选

| 依赖 | 什么时候要 |
|---|---|
| `gh` | 任务完成后建 GitHub 草稿合并请求、自动评审合并请求 |
| `agy` | 让成员或任务使用 Antigravity |
| `devin` | 用 Devin 成员 |
| `pi` | 用 Pi 成员 |
| `zcode` | 用 ZCode 成员 |

agy 和 Devin 装好并登录就行，不用写配置：服务会自动发现，私聊里 `/agents models` 看模型清单、`/agents default 名字 模型` 定模型后就能用；要固定模型或改其它项时配置键见 [config.md](config.md)，Pi、ZCode 不支持自动发现、要写配置。安装方式以各官方 CLI 的当前说明为准。没装不影响 Claude 成员。

## 6. 生成实例之后的检查

1. 向导或 scaffold 打印的“还差几样”逐条补齐；补齐后重跑 `python3 scripts/setup.py`（同一个实例目录会沿用现值），或按提示只重跑 `python3 scripts/scaffold.py <实例目录>`。
2. `python3 bridge.py --cache-check 3` 通过再装服务。它会调用真实的 Claude Code，花一点额度。
3. 服务文件按 scaffold 打印的命令安装。Linux 的 `loginctl enable-linger` 要 sudo；没有 sudo 权限就先跳过，机器重启后手动 `systemctl --user start <服务名>`。
4. 启动后看 `logs/bridge.log`。`/status` 里列出的缺依赖和配置问题先处理。

最短安装路径见 [quickstart.md](quickstart.md)；手工排障时才直接调 `scripts/scaffold.py`。
