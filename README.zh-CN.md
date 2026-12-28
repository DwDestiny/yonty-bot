# Yonty Bot

<p align="center"><a href="README.md">English</a> · <b>简体中文</b></p>

> 6.13.0 · 2026-12-28 · MIT · [English](README.md) | **简体中文**

**在飞书、企业微信群里给编程智能体派活。** 主控只协调，每个项目有一个主负责人成员，一件事交给一个负责人，在后台的独立分支上做完。服务复跑你定的验证命令，过了才报 PASS。支持 Claude Code、Antigravity（agy）、Devin 等。常驻成员按安全桶保留持久对话工作区，多轮对话跨轮连续续接，`_tmp/` 草稿不丢。

[![CI](https://img.shields.io/github/actions/workflow/status/DwDestiny/yonty-bot/ci.yml?branch=main&label=CI)](https://github.com/DwDestiny/yonty-bot/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/DwDestiny/yonty-bot?label=release)](https://github.com/DwDestiny/yonty-bot/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)](docs/quickstart.md)
[![中文官网](https://img.shields.io/badge/%E4%B8%AD%E6%96%87%E5%AE%98%E7%BD%91-dwdestiny.github.io%2Fyonty--bot%2Fzh-blue)](https://dwdestiny.github.io/yonty-bot/zh/)
[![在线文档中心](https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%E6%96%87%E6%A1%A3%E4%B8%AD%E5%BF%83-dwdestiny.github.io%2Fyonty--bot%2Fdocs-blue)](https://dwdestiny.github.io/yonty-bot/docs/)

```bash
python3 scripts/demo.py --auto --fast   # 30 秒零配置本机试玩
curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash
```

<p align="center">
<img src="docs/assets/hero/hero.zh.webp" alt="说做完，不算数。服务自己复跑一遍验证命令，没过就退回。图里的路上立着“聊天派活”“开工”“说做完了”三块牌子，红色道闸拦下了任务，旁边的小票写着 npm test · 1 failed, 11 passed，闸后的“PASS”和“你来合并”还过不去。" width="100%">
</p>

自己部署，MIT 许可。你和同事在同一个群里用：同事问代码，它当场回答，同事要改代码，你批了才开工。没写验证命令的任务，服务不复核，结论里会写明。

## 为什么是 Yonty Bot

1. **复跑验证闸门：说做完，不算数。** 派活时写下的验证命令，任务说做完后由服务自己再跑一遍。没过就带着失败输出退回同一个负责人返工，默认最多 2 次；还是没过就换更强的模型，不能换就 BLOCKED 交回。看结论，不看口头汇报。
2. **任意编程智能体都能接。** Claude Code、Antigravity（agy）、Devin、Pi、ZCode 共用同一层适配器，每家的进程内失败关闭护栏和沙箱边界一致；加一家只加适配器，不加新流程。
3. **双档傲娇/战斗脸 + 亚 2 秒热响应。** 默认 `tsundere` 日常轻度傲娇护短，遇到故障、审批、边界拒绝或对方着急自动切战斗脸。主人私聊 agy ACP 复用常驻进程，内置护栏进程内缓存执行（约 281ms 降到 6.9ms），飞书共享网关首块合卡低延迟推流。
4. **30 秒零配置本机演示 + 一行安装。** [`python3 scripts/demo.py --auto --fast`](scripts/demo.py) 用临时实例驱动真实路由、任务记录、审批闸门和复跑验证，不需要凭据、网络、API Key，退出自动清理；装的时候可以用 [`bash install.sh`](install.sh)，或者既有的 [`python3 scripts/setup.py`](scripts/setup.py)、[`pip install -e .`](pyproject.toml)、[`docker compose -f docker/docker-compose.yml up`](docker/docker-compose.yml)。

## 演示动画

<p align="center">
<img src="docs/assets/demo/demo.zh.gif" alt="13 个关键帧的流式演示动画：主控用双档傲娇/战斗脸流式回话，后台成员说做完了，服务复跑验证命令，测试没过带输出退回返工，过了写 PASS 并交回一份草稿合并请求。" width="100%">
</p>

动画取自 `python3 scripts/demo.py` 真实走的那条流：主控流式对话和双档语气、后台任务复跑验证失败并自动返工、最后 PASS 加草稿合并请求。图里不含真实人名、公司名或 ID，页眉不写未发布版本号。

## 四张 6.x 架构图

<p align="center">
<img src="docs/assets/diagrams/flow.zh.webp" alt="派活流程：从一句话到合并请求（6.x 新图）：聊天里说一件事，主控接话，项目主负责人拆活派工；同事派的等你批，你自己派的直接排队；成员在后台独立分支从头做到尾并建草稿合并请求；服务复跑验证命令，没过就在后台退回给任务改、不往群里发；评审只读看改动，要改的退回同一个成员；PASS 交回，项目主负责人复核，主控告诉你结果和要你定的事，合并由你决定。脚注：同事的活主控也能直接派成单个任务，同样等你批，由那个任务自己建草稿合并请求，再复跑验证。" width="640">
</p>

<p align="center">
<img src="docs/assets/diagrams/layers.zh.webp" alt="主控、项目主负责人、后台成员（6.x 新图）：你和同事在飞书、企业微信群聊或私聊里说话；主控每个聊天一个，日常拌嘴、故障切战斗脸，答问题、做小改动、大活转给项目主负责人；项目主负责人是成员档案，读代码、拆活、调度线上成员、复核验收，会话可换、档案常在，不自己写代码；后台任务是多引擎独立分支，有执行成员、独立检查、只读评审；红虚线表示要授权、花钱、定方向时任务直接问你；服务是普通程序不是模型，负责认身份、进程内护栏、排队、复跑验证和停工。" width="640">
</p>

<p align="center">
<img src="docs/assets/diagrams/gate.zh.webp" alt="复跑验证：说做完，不算数（6.x 新图）：任务说做完了，先不算，等服务自己查；服务在后台自己跑验证命令，独立验收的测试被改过也算没过；过了写 PASS，交给项目主负责人验收；没跑完（被叫停、被护栏拦了等）不返工，BLOCKED 上交；没过带着失败输出退回任务，默认最多退 2 次；还是没过能换更强的模型就换，不能就 BLOCKED 上交；没定验证命令的活服务不复核、结论里写明；只读角色没有提交改动的不复跑验证。" width="640">
</p>

<p align="center">
<img src="docs/assets/diagrams/boundary.zh.webp" alt="权限边界：哪些拦得住，哪些拦不住（6.x 新图）：先认人，看飞书、企业微信给的账号，不看消息里怎么自称。钩子当场拦下（进程内护栏，失败关闭）：以你的名义发消息、不在私聊却读私密目录、读代码平台凭据或改实例配置或绕 git 钩子、用引号拆分/xargs/软链越界/损坏配置绕过一律失败关闭、同事的活推 bot/ 以外分支或合并或发版、推送新增提交里的密钥或在登记设备上运行 claude。要你批（服务卡着，不批不动）：同事派的任务默认 24 小时没批作废，批了也只按同事权限跑，授权类动作要批。没有硬拦住：你派的任务不合并、不推主干、不发版靠规矩，密钥扫描会漏报、云端任务不过本地钩子，写脚本再执行看不全，主干要开分支保护兜底。多引擎共用护栏与沙箱边界：Claude/agy/Devin/Pi/ZCode 全走同一套进程内护栏；沙箱可写自己的工作树、发件箱、会话记录与放开目录，默认仍读得到本机登录态与仓库历史，网络未完全隔离。" width="640">
</p>

<p align="center">
  <a href="#一件活怎么走完">一件活怎么走完</a> ·
  <a href="#群聊示例">群聊示例</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#它怎么干活">它怎么干活</a> ·
  <a href="#安全边界">安全边界</a> ·
  <a href="#对比">对比</a> ·
  <a href="#文档">文档</a>
</p>

## 一件活怎么走完

<p align="center">
  <img src="docs/assets/screenshots/feishu-task.png" alt="飞书网页版的真实截图，节选。左边是私聊：主人说“然后你今天就先把开源推广相关的事情做了吧”，机器人回话开工；后来主人说“能合你就给合了吧”，机器人回报 3.18.0 已合进主干，附合并请求卡片，再发来飞书任务链接“yonty-bot · 开源推广一期”。右边是这条飞书任务：已完成，由智能体负责，“任务执行”里逐条列着已完成的子任务。人名和头像换过，水印去掉了，中间无关的消息和合并那条回复的后两段省掉了。" width="100%">
</p>

上图是真实截图（节选），来自作者自己的实例。左边是私聊：一句话派活，它回话开工；后来你说能合就合，它合进主干，再发来飞书任务的链接。右边是这条飞书任务：已完成，子任务做完一条记一条。人名、头像换过，水印去掉了。中间无关的消息省掉了，合进主干那条回复只留了第一段。

从头到尾的步骤：

1. 你在私聊或群里说要做什么，写上验证命令。
2. 你的话原样交给项目的主负责人（一个常驻成员），它读代码，定下这个版本做什么，自己做或分给别的成员。
3. 负责人在后台的独立分支上从头做到尾：调研、改代码、跑测试，建草稿合并请求。
4. 它说做完后，服务复跑验证命令，没过就在后台退回。过了再派一个评审只读看改动，要改的退回同一个负责人。
5. 复跑通过，结论写 PASS。机器人在你派活的那个会话里汇报，附上草稿合并请求的链接。

## 四个特点

**说做完，不算数。** 派活时写了验证命令的任务，说做完后由服务再跑一遍这条命令。没过就退回返工，默认最多退回 2 次，再不过就写 BLOCKED 交回。没写验证命令的任务，结论写“没定验证命令，服务没复核”。

**派一件事，收一个草稿合并请求。** 项目主负责人定版本、拆活、验收；项目类的活一个版本一个方案、一个负责人、一个合并请求。要读很多资料时，负责人在自己的会话里开子代理，不拆成一堆任务。只有独立检查、换机器换工具的块和评审才另开。建的是草稿，合不合由你决定，见 [docs/tasks.md](docs/tasks.md)。

**群里一起用。** 同事 @ 它问代码，不用你批，它直接查了回答。同事要改代码，它写好任务书，等你批了才开工，默认 24 小时没批就作废。谁是你，只看飞书、企业微信给的发送人 ID，消息里自称不算。

**进度记在飞书任务里。** 打开飞书任务同步后，你私聊派的活会变成飞书任务，一个方案一条，机器人负责，你关注。子任务做完一条记一条；时间、模型、花费和合并请求由服务写进任务说明，不经过模型。活做完，任务自动勾掉。你在飞书任务里把任务指派给机器人，也算派活。默认关，要给应用另开任务权限，见 [docs/usage.md](docs/usage.md#10-飞书任务同步)。

## 群聊示例

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/assets/scenes/group-banter.png" alt="摆拍的飞书群聊“shop 项目群”。老陈问早上登录一直超时，昨晚谁动的登录；小林说自己只改了个按钮颜色。老陈 @小助理 问谁改了登录超时，小助理查了提交记录：昨晚 21:40 合进主干的 #128 把登录超时从 30 秒改成了 3 秒，提交人是小林，提交说明写的是“顺手调一下按钮颜色”。两人斗嘴，老陈说“我那是信任你”，没人 @ 小助理，它接了一句“这份信任，3 秒就超时了。”小林 @ 它改回 30 秒、补一条超时测试，它回了一份等周宇批的任务书。周宇回 /approve shop#31，它回“批了，shop#31 排上了。”最后周宇说这周奶茶老陈和小林请。" width="100%"></td>
    <td width="50%" valign="top"><img src="docs/assets/scenes/group-work.png" alt="摆拍的飞书群聊“shop 项目群”。周宇 @小助理：下单页库存剩 5 件以内时显示“仅剩 N 件”，验证用 npm test。小助理回复转给 shop 的项目主负责人，接着一条“【shop】”开头的消息说这一版只做这一件，派了 shop#32。小苏 @ 它问库存不够时下单接口返回什么，它答返回 409，错误码 STOCK_NOT_ENOUGH，在 src/order/create.ts 的 createOrder 里。后来它回报做好了：服务复跑 npm test 通过，评审也过了，附上合并请求链接，建议合并。小苏说：“这么快？我需求文档还没写完。”周宇说：“你先写着，我看完改动就合。”" width="100%"></td>
  </tr>
</table>

- **斗嘴（左图）。** 登录超时，老陈和小林互相甩锅。机器人查了提交记录，找出是谁改的。这个群开了旁听，没人 @ 它，它也接了一句梗。小林要改回去，它写好任务书在群里 @ 你，你批了才开工。
- **干活（右图）。** 你在群里派活，机器人把话原样转给绑定项目的主负责人（一个常驻成员）。它在群里回话（图里是“【shop】”开头的那条），派一个负责人。负责人干活时，同事 @ 它问接口，它当场回答。做完后服务复跑 `npm test`，评审也过了，它在你那条消息下面汇报，附上合并请求。

两张图是摆拍：人名、群名、台词都是编的，界面是飞书网页版。蓝色气泡的“周宇”是你，深色“Y”头像的“小助理”是机器人。机器人的话里，等你批的任务书、“批了，……排上了”，以及“【shop】”开头和“派了 ……”这一句，是服务的固定格式，照代码原样写。其余几句是编的例子，真用时由模型自己写。逐条对照见 [docs/assets/source/scenes/README.md](docs/assets/source/scenes/README.md)。

## 适合的场景

下面的原话可以直接复制，`shop` 换成你的仓库名。

**一个人管几个仓库。** 私聊派活。

> 给 shop 的登录接口加失败次数限制，5 次后锁 10 分钟。补测试，用 `npm test` 验证。

**团队群里问代码。** 同事 @ 它就行。

> @小助理 shop 的下单接口在哪个文件？库存不足时返回什么错误码？

**想让它在飞书群里看着，但别吵。** 这个功能叫旁听：没 @ 它的消息它也看，默认不出声。只有飞书群有，默认没有群打开，由你逐群打开。

> @小助理 /listen on

**飞书和企业微信都用。** 两边可以同时接，共用一份规则文件，里面写人设、语气和边界。

> 把今天 shop 在做的任务列一下，说说各自到哪一步了。

### 什么时候别用

- 你要网页管理后台。这里没有，操作都在聊天里。
- 你没有一台能常开的机器。
- 你要用的智能体不在支持的几家里（见[现在的限制](#现在的限制)）。
- 你要接 Slack、Telegram。这里只有飞书和企业微信。
- 群里有你不信任的人，又没法收窄应用的可用范围。机器人没有发送人名单，能找到它的人就能让它在你的机器上读代码、跑命令。
- 你想用别人的账号跑。

## 快速开始

### 30 秒零配置试一下

```bash
python3 scripts/demo.py              # 交互式走一遍
python3 scripts/demo.py --auto --fast   # 非交互，适合自动化检查
```

演示会建一个临时实例，用假 IM 和确定性智能体桩驱动真实的路由、审批闸门、任务记录和复跑验证，退出时自动清理；不读你的家目录或任何真实实例，不联网，不需要 API Key 或 IM 凭据。脚本见 [scripts/demo.py](scripts/demo.py)。

### 安装入口

| 方式 | 命令 | 适合 |
|---|---|---|
| 命令行上手向导（既有） | [`python3 scripts/setup.py`](scripts/setup.py) | 检测智能体、校验飞书/企业微信凭据、生成实例 |
| 一行安装 | [`bash install.sh`](install.sh) | 新 Linux 服务器；校验 Python 3.9+ 与 git、克隆/更新仓库后启动交互式上手向导 |
| 可编辑 Python 包 | [`pip install -e .`](pyproject.toml) | 贡献代码和本地开发 |
| 容器 | [`docker compose -f docker/docker-compose.yml up`](docker/docker-compose.yml) | 可复现的自托管部署 |

一行安装：`curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash`（或在已克隆的仓库里运行 `bash install.sh`）会校验 Python 3.9+ 与 git，克隆或更新源码，然后启动交互式 [`scripts/setup.py`](scripts/setup.py) 向导。加 `--demo` 改为直接跑 30 秒本地演示，`--dry-run` 只检查不写盘，`--no-setup` 只克隆/更新。向导生成实例并打印服务安装命令，不替你安装或启动服务。

容器：镜像默认 `CMD` 运行安全的四场景演示（`cli.py demo --auto`），不需要凭据。生产自托管时，在仓库外创建实例（`python3 scripts/setup.py` 默认落在 `~/work/mybot`；设置 `YONTY_INSTANCE_DIR=~/work/mybot` 挂载到 compose 默认卷 `${YONTY_INSTANCE_DIR:-../../yonty-instance}:/data/instance`），并按 [docker/docker-compose.yml](docker/docker-compose.yml) 注释覆盖 `command` 启动 `python3 /data/instance/bridge.py`；在仓库根运行 `docker compose -f docker/docker-compose.yml up`。

统一命令行入口是 [scripts/cli.py](scripts/cli.py)（`yonty-bot version|demo|doctor|setup|proto|help`）；[pyproject.toml](pyproject.toml) 打包 `app/` 及全部运行时资源，容器配置在 [docker/](docker/)（[Dockerfile](docker/Dockerfile)、[docker-compose.yml](docker/docker-compose.yml)）。`python3 -m pip install -e .` 后可运行 `yonty-bot doctor [--lang en|zh]` 只读体检本机 Python、git、Node.js 和智能体 CLI，也可用 `yonty-bot --help` 看全部命令；检出里不装也能直接 `python3 scripts/cli.py <子命令>`。

要用你自己的 Claude 订阅。装之前先看[什么时候别用](#什么时候别用)、[费用和订阅](#费用和订阅)、[安全边界](#安全边界)。

先备好一台常开的机器（推荐 Linux 服务器）、装好并登录的 Claude Code 和 `lark-cli`、一个已发布的飞书自建应用。版本要求和可选组件见下面的清单。

<details>
<summary><b>前置清单</b>：机器、命令行工具、飞书应用、Node.js 版本、可选组件</summary>

- **一台常开的机器**：推荐有 systemd 的 Linux 服务器。受支持的 Linux 是 Debian 12/13、Ubuntu 22.04/24.04、Rocky Linux 9、Fedora 最新（CI 在这六个官方容器镜像里真装、真升级、起服务自检）；Windows 和 Alpine 不支持。退出登录后还要跑，需执行 `sudo loginctl enable-linger`。Mac 可以试，部分功能没有，合上盖子收不到消息。
- **Claude Code**：照[官方说明](https://code.claude.com/docs/en/setup)装好并登录。机器人用它的账号和额度。npm 包 2.1.332 要求 Node 22 以上。
- **`lark-cli`**：npm 包 [`@larksuite/cli`](https://www.npmjs.com/package/@larksuite/cli)，要 Node 16 以上。装好并登录。
- **飞书自建应用**：开机器人能力、加权限、订阅事件、发布版本，四项都要人在后台做，见 [docs/setup.md](docs/setup.md)。用长连接，不需要公网回调地址。
- **Node.js**：三个 npm 包要求不同，`lark-cli` 16 以上，`wecom-cli` 18 以上，Claude Code 的 npm 包 22 以上。都装就直接用 22 或更新的。
- **Python 3.9 以上、git**
- **其他智能体（可选）**：Antigravity（`agy`）、Devin、Pi、ZCode 要自己装并登录，在 `tasks.agents` 里配，见 [docs/config.md](docs/config.md)。
- **`gh`（可选）**：在 GitHub 上建草稿合并请求要用。
- **bwrap**（Linux 必装；Debian/Ubuntu：`sudo apt install bubblewrap`，Rocky/Fedora：`sudo dnf install bubblewrap`）：限定了读取范围的定时任务、ZCode 任务要用；Linux 上缺了它 `/upgrade` 不升。
- **企业微信（可选）**：`wecom-cli` 1.3.4 要 Node 18 以上。扫码建智能机器人，同一个机器人只能有一条长连接，见 [docs/wecom.md](docs/wecom.md)。

</details>

> [!IMPORTANT]
> 拉群之前，先在飞书后台收窄应用的可用范围。机器人私聊全收，群里 @ 它就收。

前置备好后：

1. 克隆仓库，进入目录。

   ```bash
   git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
   ```

2. 跑命令行上手向导：

   ```bash
   python3 scripts/setup.py
   ```

   它会检测已装、已登录的智能体，校验飞书或企业微信凭据，生成实例并做依赖体检。它只告诉你该自己跑哪条登录命令，不替你登录。
3. 照向导打印的命令装好服务。向导只生成文件、打印命令，不替你启动服务。
4. 在聊天里发向导打印的第一句话，再按 [docs/quickstart.md](docs/quickstart.md) 逐条验收。

完整步骤、非交互 `--answers` 模式和手工排障见 [docs/quickstart.md](docs/quickstart.md)。先装好并登录要用的智能体；换了 CLI 安装位置要重新生成实例。也可以让 Claude Code 照 [docs/guide.md](docs/guide.md) 帮你装。

**补丁版默认自动装**：`lark-cli`、`wecom-cli`、`mcporter` 出补丁版会自动更新。Claude Code 的新版在它名下没有任务在跑时自动换（装进独立目录、自测过了才换）；其余非补丁版先问你。`updates.enabled` 设成 `false` 就关掉。Yonty Bot 自己有新版只私聊提醒你，发 `/upgrade` 升；想让它自己升补丁版，开 `updates.auto_patch`。

## 它怎么干活

<p align="center">
<img src="docs/assets/diagrams/flow.zh.webp" alt="派活流程：从一句话到合并请求（6.x 新图）：主控接话，项目主负责人拆活派工；同事派的等你批，自己派的直接排队；成员在后台独立分支做完并建草稿合并请求；服务复跑验证，没过在后台退回任务改；评审只读看改动；PASS 交回，项目主负责人复核，合并由你决定。" width="640">
</p>

你是装机器人的人，文档里叫“主人”。各个角色这样分工：

- **主控**：聊天里跟你和同事说话的那个。答问题，做几分钟的小改动。大活先问清目标、范围和怎么算做完，再用 handoff 把你的原话原样交给这个项目的成员，不改写、不转述。
- **成员（项目主负责人）**：常驻的智能体，可以是任意一家支持的 Agent（Claude Code、agy、Devin 等），有自己的上下文、权限和档案。你的话原样直达它，它读代码、定版本、拆活、验收，也能派下级成员；你可以用 `/talk 成员名` 直接和它对话。
- **负责人**：在后台用自己的工作树和 `bot/` 分支，把一个版本从调研、改代码、跑测试一直做到建草稿合并请求。
- **评审**：负责人做完后，由负责人派来只读看改动。要改的退回同一个负责人。
- **独立检查**：跟写代码的人分开做的检查，例如密钥扫描、干净环境照文档装一遍。各推各的分支，由负责人合进来。
- **服务**：普通程序，不是模型。认身份、排队、复跑验证命令、停工，都由它执行。

派活和回报：

- **同事派的活**：主控写任务书，你批了才开工。
- **排队**：文件撞了，或者前一个没做完，后面的排队。
- **回报**：任务说做完后，服务复跑验证命令。回报的第一行是结论：PASS，或者卡在哪。主控用几句话告诉你结果和要你拍板的事。
- **合并请求**：一个版本只建一个草稿合并请求，合不合由你决定。

> [!NOTE]
> 看到草稿合并请求，不代表验证过了，要看结论。默认的 Claude 任务先推分支、建草稿合并请求，然后服务才复跑验证。在 Claude 云端跑的任务和 ZCode 任务反过来，复跑过了才由服务建。建草稿支持 GitHub 和阿里云 Codeup，别的平台给你分支名。

<details>
<summary><b>复跑验证的几种结果</b>：过了、没过、还是没过、没跑完</summary>

<p align="center">
<img src="docs/assets/diagrams/gate.zh.webp" alt="复跑验证：说做完，不算数（6.x 新图）：任务说做完了先不算，服务在后台自己跑验证命令，独立验收的测试被改也算没过；过了写 PASS 交项目主负责人验收；没跑完不返工，BLOCKED 上交；没过带着失败输出退回，默认最多 2 次；还是没过能换更强的模型就换，不能就 BLOCKED；没定验证命令的不复核，结论里写明；只读角色没提交改动的不复跑验证。" width="640">
</p>

</details>

<details>
<summary><b>分工图</b>：主控、项目主负责人（成员档案）、后台多引擎成员，以及服务管的事</summary>

<p align="center">
<img src="docs/assets/diagrams/layers.zh.webp" alt="主控、项目主负责人、后台成员（6.x 新图）：你和同事说事；每个聊天一个主控，日常拌嘴、故障切战斗脸；项目主负责人是成员档案，不自己写代码；后台任务是多引擎独立分支，有执行成员、独立检查和只读评审；要授权、花钱、定方向时任务直接问你；服务是普通程序，负责认身份、进程内护栏、排队、复跑验证和停工。" width="640">
</p>

</details>

## 更多能力

- **飞书菜单和卡片**：在飞书开发者后台配好自定义菜单后，点一下就能看成员名单、项目、等你处理的事和任务，也能从成员卡片上直接开始跟某个成员对话（`/talk 成员名`，`/back` 回主控）。卡片的按钮在手机上会自动换行。菜单要你自己在后台配，见 [docs/feishu-menu.md](docs/feishu-menu.md)。
- **多家 Agent**：成员和任务可以用 Claude Code、Antigravity（agy）、Devin、Pi、ZCode，服务对每一家都用同一套护栏拦。`/agents` 看各家程序的已装版本和有没有新版：Claude Code、agy、Devin、Pi 没任务在跑时自动换，装进独立目录、自测过了才换，没过不换并给 `skip`、`issue` 两个选项；在跑的任务一直用它开工时那一份程序。别的家主人点一下原地更新，更新后自检不过就暂停这家派活。见 [docs/config.md](docs/config.md)。
- **Devin 云端会话（可选，默认关）**：需要 macOS、Windows 或显卡的活可以放到 Devin 的云端机器上做。只有你列进名单的 GitHub 仓库能上云，云端不过本机的钩子，按 Devin 套餐额度计。见 [docs/config.md](docs/config.md)。
- **自动评审合并请求**：GitHub 的合并请求打开或有新推送时，由一个只读的评审成员评审，意见发到合并请求上。要自己配 webhook，见 [docs/webhook.md](docs/webhook.md)。
- **固定负责人和记录**：一块长期的工作（例如登录、支付对账）有固定负责人。它能接着上次的会话就接着干，换了新会话就先读记录：现状、待办、上次定了什么。见 [docs/tasks.md](docs/tasks.md)。
- **先写好验收测试**：派活时写 `验收: 独立`，开工前由另一个角色看任务书和现有代码写测试。开发改了这些新测试，有验证命令时会被退回，你可以放开。测试没写成时照常开工，结论会写明。见 [docs/tasks.md](docs/tasks.md)。
- **定时任务**：每个定时任务有自己的权限范围，不超过创建它的人。默认连续失败 3 次就暂停。限定了读取范围的要装 bwrap，没装就不跑。见 [docs/schedules.md](docs/schedules.md)。
- **内存够才开工**：服务看内存余量和压力决定开不开新任务，发 `/why shop#3` 看理由（`shop#3` 是任务编号）。见 [docs/tasks.md](docs/tasks.md)。
- **agy 也能做结构化判断**：agy 走 `stream-json` 时用原生结构化输出，没装 Claude 也能拿它做旁听插话判断和独立验收判断；它只回一段文字时不插话，老版本不认这个参数会说清原因、算这一轮没跑成。见 [docs/config.md](docs/config.md)。
- **带范围成员读项目外文件**：带范围的成员用命令读项目外的文件时，在沙箱里看不到或会被读边界护栏当场拦下，回执给出可照抄的 `tasks.py member --do set` 申请命令（扩读范围用这条，不用 `tasks.py grant`；批了从新开的一轮起生效）；写文件、说明文字和已批准范围不受影响。见 [docs/members.md](docs/members.md)。
- **旁听**：约 40 秒用你的飞书身份拉一次群消息，按“不是主人”的权限处理。插话之后冷却 10 分钟。见 [docs/boundary.md](docs/boundary.md)。
- **回复更快**：主人私聊的 agy ACP 复用常驻进程（`reuse=1`），内置护栏改为进程内缓存执行（整条护栏链约 281ms 降到 6.9ms），飞书共享网关按流串行、首块合卡低延迟推流，企业微信支持真流式分片回复（流式会话过期自动补推全文）。见 [CHANGELOG.md](CHANGELOG.md)。
- **省 token**：固定提示前缀、接着没过期的会话用、缓存过期前先压缩、便宜的活用便宜的模型。见 [docs/cache.md](docs/cache.md)。

- **开放控制协议。** `yonty-bot proto` 为外部桌面/Web/IDE 客户端开放 YCP v1 `bot.*`，可附着运行中的实例或独立启动；含原生 `app` 渠道。见 [docs/proto.md](docs/proto.md)。

## 费用和订阅

- Yonty Bot 免费，MIT 许可。
- 要你自己的 Claude 订阅。不管谁 @ 它，都用这台机器上登录的 Claude 账号和额度。成员或任务换用 agy、Devin 等别家 Agent 时，用的是你在这台机器上登录的那家账号和额度。
- Anthropic 目前把 `claude -p` 计入订阅额度，官方用词是“For now”，规则可能变。见[官方说明](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)（2026-11-25 查看）。
- 后台任务到预估花费就停下交回，主控可以决定续不续。聊天没有这个上限。
- 订阅额度用得快、方案花超了，它会私聊提醒你，只提醒，不停活。
- 任一额度窗口用到 95%，或者撞了限额，服务自动暂停 Claude 任务，私聊告诉你，额度刷新后接着干。在 Claude 云端跑的任务停不了。`tasks.quota_pause` 改这条线，设成 0 关掉。
- 可选的判断接口默认关。缺省后端 `rules` 在本机判断，不联网、不花钱；升级上来的老实例没写过后端、但 jev 钥匙文件已经配好的，沿用 jev（外部付费接口）。ZCode 任务用你自己的配置。

## 安全边界

<p align="center">
<img src="docs/assets/diagrams/boundary.zh.webp" alt="权限边界：哪些拦得住，哪些拦不住（6.x 新图）：先按飞书、企业微信账号认人；钩子当场拦下（进程内护栏，失败关闭）；要你批的；没有硬拦住的；多引擎共用护栏与沙箱边界，以及沙箱里仍然读得到的。" width="640">
</p>

### 谁能让它干什么

- 身份只看飞书、企业微信给的发送人 ID。机器人没有发送人名单，谁能找到它，由应用可用范围和拉没拉进群决定。
- 同事不用你批就能问。同事触发的会话能在这台机器上读代码、跑命令，受权限模式（默认 `auto`）和钩子限制。
- 同事触发的会话和任务只能推 `bot/` 分支，`gh` 只能建草稿、查看、提 issue 和评论。你触发的，`git` 命令不能强推或删除 main/master，普通推送不限分支。“不合并、不推主干”对你的任务只是提示词规矩，**主干请再开分支保护**。
- 本机会话推送前，钩子查新增提交里有没有密钥，命中就拦，你触发的也查。它只认固定格式的令牌、私钥、密钥文件和写死的长密钥，会漏报，扫描出错时放行。在 Claude 云端跑的任务不过这个钩子。
- 默认由钩子拦住：以你的名义发、改、撤飞书消息，以你的名义发企业微信消息和邮件。`identity.owner` 设成 `user` 会放开飞书这条。
- 在你的私聊以外读私密路径，由钩子和拒绝表拦。哪些算私密由你配置。

> [!WARNING]
> 不接受同事触发的会话用你的身份读飞书聊天记录，就把 `identity.others` 改成 `bot`。默认设置下，同事触发时能用你的身份读，不转述只靠规则文件。

### 拦得住和拦不住

- 钩子按命令文字拦，挡得住直接做法，挡不住写脚本再执行、`python -c` 这类绕法。
- 默认的聊天和普通任务不在沙箱里，跟你用同一个系统用户。带权限范围的定时任务和 ZCode 任务进沙箱。沙箱不隔离网络。
- 能跑命令的 Claude 会话读得到这台机器上的登录凭据，定时任务的沙箱里也一样。请用可信的机器。

### 内容发到哪里

- 会话内容、读到的代码、前文和旁听消息，由 `claude` 发给 Anthropic。飞书群默认带最近 2 小时最多 20 条前文，私聊带 24 小时。企业微信没有前文。
- 每天查一次更新，访问官方 npm 源、GitHub 和源码仓库。
- 可选的判断接口（配置里叫 `decide`）默认关。`decide.enabled` 一改成 `true`，模板里的 `points.ambient` 是 `shadow`，旁听判断就开始跑；缺省后端 `rules` 在本机判断，不外发。`shadow` 的意思是结果只记录、不生效；换成外部后端时，内容照样发出去。

<details>
<summary><b>判断接口打开后发什么、发到哪里、怎么关</b></summary>

- **`points.ambient`（旁听）**：机器人和主人的名字。每条消息的时分、发送人名字、用户 ID 和文字，单条最多 400 字。规则文件里旁听那一节的前 3000 字。整批最多 2 万字。
- **`points.task`（派活，模板里没有，要自己加）**：任务标题和完整任务书，最多 2 万字。只有 `jev` 后端会发，只对服务自动定模型的开发活。同事派的，你批准之前就会发。

- 消息文字和任务书里的密钥按格式替换。手机号、邮箱、IP 原样发。
- 缺省后端 `rules` 只在本地判断。选 `jev` 发给外部接口，选 `openai` 发给你填的地址，选 `haiku` 时旁听内容由本机 `claude` 发给 Anthropic。
- 要关：把 `decide.enabled` 设成 `false`，或者把对应的 `points.*` 改成 `off`，然后重启服务。

</details>

### 登录和条款

Yonty Bot 是独立项目，与 Anthropic 无关。它是驱动本机官方命令行的连接工具。Claude 部分运行你在这台机器上装好、登录好的 `claude` 命令，Yonty Bot 的服务不抽取、不转发 Claude 登录令牌。

使用者自行阅读并遵守所用服务的条款，例如 [Claude Code 法律与合规](https://code.claude.com/docs/en/legal-and-compliance) 和 [Anthropic 消费者条款](https://www.anthropic.com/legal/consumer-terms)。

细节见 [docs/boundary.md](docs/boundary.md)。配置、聊天状态和任务数据在实例目录里，不进本仓库。

## 现在的限制

- 主线是 Claude Code。Antigravity（agy）、Devin、Pi 能当成员和任务的智能体，细节见 [docs/config.md](docs/config.md)；ZCode 默认关闭，启动器要自己提供。Codex 还没有实现。
- Devin 云端会话（可选）按套餐额度计，不过本机的钩子；云端免费档官方不让服务开的会话用。
- 没写验证命令的任务，服务不复核。只读角色没有提交时也不跑验证。
- 固定负责人的记录、先写验收测试，在真实项目上的数据还在积累。
- Mac 没有实测，服务挂掉后的报警和 `/upgrade` 升级命令靠 systemd，Mac 上没有。
- 没有网页后台。
- 服务固定回执默认中文；`language: en` 时，已迁入 `app/i18n.py` 的界面和回执用英文，还没迁移完的仍是中文。模型自己写的话跟模型走。
- 文档以中文为主；`docs/en/` 已有 quickstart、setup、usage、troubleshooting、members、schedules、wecom、feishu-menu、architecture、tasks、boundary、faq、comparison、proto 的英文版。

## 对比

Yonty Bot 只把一条路做到头：从聊天派活到验证过的草稿合并请求。下表概括各家 README 在 2026-11-25 写的功能；README 没写不等于没有。逐项说明和边界见 [docs/comparison.md](docs/comparison.md)（英文：[docs/en/comparison.md](docs/en/comparison.md)）。

| 项目 | 聊天渠道 | 编程智能体 | 复跑验证闸门（服务重跑你定的命令） | 一件事 -> 一个独立分支草稿 PR | 同事改动要主人批 | 自托管 / 许可 |
|---|---|---|---|---|---|---|
| **Yonty Bot** | 飞书/Lark、企业微信 | Claude Code、agy、Devin、Pi、ZCode | **有，失败关闭，可返工和升档** | **有，按版本** | **有，带权限范围和过期** | MIT |
| cc-connect | 多渠道（README） | 多智能体（README） | 未写明 | 未写明 | 未写明 | 自托管 |
| lark-coding-agent-bridge | 飞书/Lark | Claude Code | 未写明 | 未写明 | 经 wardendeck 逐次审批 | 自托管 |
| wardendeck | 非聊天桥接 | 工具调用护栏/审计 | 不适用 | 不适用 | 逐次审批和审计 | 自托管 |
| emdash | 桌面工作台 | 多智能体（README） | 未写明 | 未写明 | 未写明 | 桌面应用 |
| orcha / cc-lark | 飞书/Lark | 多智能体 / Claude | 未写明 | 未写明 | 未写明 | 自托管 |

Yonty Bot 的不同之处：

- **项目主负责人**是带成员档案的常驻成员；一个版本只有一个负责人、一个草稿合并请求。会话可以换，档案常在。
- **服务而不是模型**复跑验证命令，失败退回同一个负责人，结论里记 PASS 或 BLOCKED。
- **同事**要改代码要等主人批，批了也只按同事权限跑；身份只看 IM 发送人 ID，不信消息里自称。
- 同一套**进程内、失败关闭的护栏链**和沙箱边界覆盖所有支持的引擎。

## 文档

先看 [文档索引](docs/README.md)。英文用户文档在 `docs/en/` 下；完整参考以中文为主，下面标了英文版。

- 30 秒演示和首次安装：[docs/quickstart.md](docs/quickstart.md)（[English](docs/en/quickstart.md)）、[docs/setup.md](docs/setup.md)（[English](docs/en/setup.md)）、[docs/guide.md](docs/guide.md)
- 分层、团队和路由：[docs/architecture.md](docs/architecture.md)（[English](docs/en/architecture.md)）
- 后台任务、编号、审批、复跑验证：[docs/tasks.md](docs/tasks.md)（[English](docs/en/tasks.md)）
- 身份、私密内容、钩子和沙箱边界：[docs/boundary.md](docs/boundary.md)（[English](docs/en/boundary.md)）
- 定时任务和权限范围：[docs/schedules.md](docs/schedules.md)（[English](docs/en/schedules.md)）
- 日常怎么用、命令表：[docs/usage.md](docs/usage.md)（[English](docs/en/usage.md)）
- 飞书后台、企业微信、飞书菜单：[docs/setup.md](docs/setup.md)、[docs/wecom.md](docs/wecom.md)（[English](docs/en/wecom.md)）、[docs/feishu-menu.md](docs/feishu-menu.md)（[English](docs/en/feishu-menu.md)）
- 成员、线和触发器：[docs/members.md](docs/members.md)（[English](docs/en/members.md)）
- 常见问题：[docs/faq.md](docs/faq.md)（[English](docs/en/faq.md)）
- 开放控制协议：[docs/proto.md](docs/proto.md)（[English](docs/en/proto.md)）
- 对比说明：[docs/comparison.md](docs/comparison.md)（[English](docs/en/comparison.md)）
- 查全部配置项：[docs/config.md](docs/config.md)
- 缓存和 token：[docs/cache.md](docs/cache.md)
- 按现象排障：[docs/troubleshooting.md](docs/troubleshooting.md)（[English](docs/en/troubleshooting.md)）

贡献见 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题见 [SECURITY.md](SECURITY.md)，版本变化见 [CHANGELOG.md](CHANGELOG.md)。许可：[MIT](LICENSE)。README 里的主视觉和示意图是 AI 生成的，不在 MIT 许可范围内，见 [docs/assets/README.md](docs/assets/README.md#来源与许可)。
