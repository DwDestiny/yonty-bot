# 上手：从零到第一次派活

> 5.0.2 · 2026-12-06 · 维护：Yonty Bot contributors

这篇走最短路径：装好服务，配一个飞书应用，私聊机器人收到回复，给新仓库指定主负责人，派一个后台任务并看到回报。每一步都写“看到什么算成功”。文中的路径和名字是示例，换成你自己的。

- 飞书后台的点选清单见 [setup.md](setup.md) 第 3 节。
- 全部配置项见 [config.md](config.md)，排障见 [troubleshooting.md](troubleshooting.md)。
- 也可以让 Claude Code 照 [guide.md](guide.md) 帮你装；下面是手动版。

## 0. 先弄清三个角色

- **主人**是装机器人的你。服务只认你的飞书发送人 ID，消息里自称“我是老板”不算数。
- **主控**只协调。它不直接替你派后台任务，而是把你的原话交给负责的成员。
- **项目主负责人**是每个项目里的一个成员。项目没有主负责人，`handoff` 和 `dispatch` 都不会开工。

机器人用这台机器上登录好的 Claude Code 账号和额度。能跑命令的会话和你用同一个系统用户，请把服务放在可信的机器上。

## 1. 准备机器

做什么：在要装机器人的机器上检查这些命令。

```bash
python3 --version         # 需要 3.9 以上
git --version
node --version
npm --version
claude --version
lark-cli --version
systemctl --user is-system-running
bwrap --version
systemd-run --version
```

看到什么算成功：每条都打印版本号或状态；`systemctl` 打印 `running` 或 `degraded` 即可，报连接错误或找不到用户 manager 才处理。Node 用 22 或更新的（Claude Code 的 npm 包要求最高）；`bwrap` 和 `systemd-run` 是 Linux 依赖。Mac 没有它们，差异见 [setup.md](setup.md) 第 1 节。

缺什么补什么：

```bash
sudo apt install git bubblewrap
npm install -g @anthropic-ai/claude-code
npm install -g @larksuite/cli
```

装完 Claude Code 后运行一次 `claude` 登录。先装好 `claude` 和 `lark-cli` 再跑第 4 步的 scaffold；后装的，装好后要重跑 scaffold，服务的 PATH 才会带上它们。

卡住去哪看：[troubleshooting.md](troubleshooting.md) 第 1 节“命令找不到”。

## 2. 建飞书应用并登录

做什么：

```bash
lark-cli config init --new
lark-cli auth login
```

然后在飞书开发者后台完成四件事：开机器人能力、加三项消息权限、订阅 `im.message.receive_v1`（长连接）、发布版本。逐项清单见 [setup.md](setup.md) 第 3 节。不要开“读取群内所有消息”。

看到什么算成功：先不要启动服务，在一个终端运行：

```bash
lark-cli event consume im.message.receive_v1 --as bot
```

再在飞书里私聊机器人发一句话。终端打印一行 JSON 就算成功；按 `Ctrl+C` 结束这条命令。

卡住去哪看：[setup.md](setup.md) 第 4 节；还没解决再看 [troubleshooting.md](troubleshooting.md) 第 5 节“机器人不回”。

## 3. 克隆仓库，准备实例目录和试验仓库

做什么：

```bash
git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
mkdir -p ~/work/mybot
cp app/config.example.json ~/work/mybot/config.json
bash scripts/ids.sh
```

再准备一个小的 git 仓库做试验。它要在后面配置的 `workdir` 下面。本文用 `~/work/demo-shop` 举例；你也可以直接用已有仓库。

```bash
mkdir -p ~/work/demo-shop
cd ~/work/demo-shop
git init -q
printf 'def add(a, b):\n    return a + b\n' > calc.py
git add calc.py
git -c user.name=You -c user.email=you@example.com commit -qm init
cd - >/dev/null
```

看到什么算成功：`scripts/ids.sh` 打印 `bot_open_id` 和 `owner_open_id`；`git -C ~/work/demo-shop rev-parse --show-toplevel` 打印仓库路径。

卡住去哪看：`ids.sh` 取不到值时会写出缺哪一项和怎么办。

## 4. 填 config.json，生成实例

做什么：编辑 `~/work/mybot/config.json`，至少改这几项。

| 字段 | 填什么 |
|---|---|
| `name` | 机器人的名字，跟飞书应用名一致 |
| `owner_name` | 你的名字 |
| `owner_open_id`、`bot_open_id` | `scripts/ids.sh` 打印的两个 ID |
| `workdir` | 放代码仓的目录，本文用 `~/work`；不能是实例目录 |
| `add_dirs` | 额外可读写的目录；没有就写 `[]` |
| `private.paths`、`private.search_roots` | 你的私密目录和搜索排除；没有就把两个列表写成 `[]` |

检查 JSON 并生成实例：

```bash
python3 -m json.tool ~/work/mybot/config.json > /dev/null && echo JSON_OK
python3 scripts/scaffold.py ~/work/mybot
```

看到什么算成功：scaffold 打印 `服务文件：`、`安装：` 和 `完成（Yonty Bot v…）`。实例目录里有 `bridge.py`、`tasks.py`、`rules.md`、`hooks/`、`workflows/` 和服务文件。

要知道的几件事：

- scaffold 只生成文件和打印安装命令，不替你启动服务。
- 新装时 `workdir` 不存在会停下，先建好再重跑。
- 没装 `claude` 或 `lark-cli` 不拦生成，末尾会列进“还差几样”。
- 生成后读一遍 `~/work/mybot/rules.md`，按你的情况改私密内容的名单和边界。改守则不用重启，下一个会话生效。

## 5. 验证缓存，装服务并启动

做什么：

```bash
cd ~/work/mybot
python3 bridge.py --cache-check 3
```

看到什么算成功：结论是“正常”。这条命令会调用真实的 Claude Code，花一点额度。报错时它打印“缓存检查没跑完：原因”并以退出码 1 结束；按原因处理，或读 [cache.md](cache.md)。

然后执行 scaffold 打印的安装命令。Linux 上展开后通常是：

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/work/mybot/fcb-mybot.service ~/.config/systemd/user/ \
  && systemctl --user daemon-reload && systemctl --user enable --now fcb-mybot
sudo loginctl enable-linger $USER
```

服务名默认是 `fcb-<实例目录名>`。Mac 生成的是 launchd 的 `.plist`，同样执行 scaffold 打印的安装命令。

看到什么算成功：

```bash
systemctl --user status fcb-mybot
tail -f ~/work/mybot/logs/bridge.log
```

`status` 显示 `active (running)`；日志能看到启动行，没有连续 Traceback。

卡住去哪看：[troubleshooting.md](troubleshooting.md) 第 4 节“服务没起来”。

## 6. 私聊第一句话

做什么：在飞书里私聊机器人：

```text
在吗
```

看到什么算成功：几秒内你的消息上出现处理中的表情，随后机器人先回复一条固定欢迎：它是什么、现在能做的三件事、下一步怎么给一个仓库建负责人；这句“在吗”也照常交给主控回复。欢迎每个主人只发一次，状态存在 `state/owner-welcome.json`。从旧版本升上来的实例，升级前已经和机器人聊过或有成员、任务的，不会再收到这条欢迎。日志里有一行 `recv`。

卡住去哪看：没有反应，先看 `logs/bridge.log` 有没有 `recv`。没有就是没收到消息，回第 2 节单独验证；有 `recv` 没回复，看后面的报错。

## 7. 给新仓库指定主负责人

这一步不能省。5.0 起，新仓库第一次派活前必须先有主负责人。

做什么：在私聊里发：

```text
/projects init ~/work/demo-shop Max
```

成员名可以不写，服务会用项目名加一个默认名字。看到什么算成功：机器人回复 `demo-shop 的主负责人 Max 建好了`，并给出下一句直接派活的例句。再发：

```text
/projects
```

列表里 `demo-shop` 一行有 `主负责人 Max`。

卡住去哪看：仓库路径不对、成员名冲突或指定失败时，回执会直接写原因。手工命令（`tasks.py member --do add`、`tasks.py project --do set`）的细节见 [members.md](members.md) 第 8 节。

## 8. 派第一个后台任务

新项目默认没有派活闸门；这个一次性小活不用先登记方案。做什么：直接对 Max 说：

```text
Max：在 ~/work/demo-shop 里给 calc.py 的 add() 补一个 unittest 测试。
验证命令用 python3 -m unittest。派成后台任务，做完告诉我。
```

看到什么算成功：

1. 你的消息上出现 `DONE` 表情，或收到一条说明已送到 Max 的消息。
2. 随后看到一条说明任务已排上的消息，里面有任务编号（例如 `demo-shop#2`）。编号以这条消息为准；直接对成员说的那一轮本身也是一个任务，所以第一个后台任务不一定是 `#1`。
3. 发 `/tasks` 能看到任务；发 `/task demo-shop#N`（换成消息里的编号）能看到进度。
4. 完成后收到回报。写了验证命令时，结论为 `PASS` 才表示服务自己复跑 `python3 -m unittest` 通过。
5. 任务分支叫 `bot/demo-shop-N-<月日>`。本地试验仓库没有远端，所以没有合并请求；仓库有 GitHub（`gh` 登录好）或 Codeup 远端时，才会建草稿合并请求。

没写验证命令的活，结论是“没定验证命令，服务没复核”。不要把它当成“已验证”。

卡住去哪看：`/why demo-shop#N` 看为什么还没开工；验证和合并请求的规则见 [usage.md](usage.md) 第 4、5 节。

## 下一步

- 用 Claude 之外的智能体（agy、Devin）：在这台机器装好并登录它的官方 CLI，私聊机器人 `/agents models` 看模型清单，`/agents default agy 模型名` 定模型，之后成员和派活就能选它，不用改 config.json。细节见 [config.md](config.md) 的“智能体自动发现和模型清单”。
- 直接对成员说话、看成员和项目：[members.md](members.md)。
- 日常使用、补充、取消、定时和云端：[usage.md](usage.md)。
- 任务全流程和命令表：[tasks.md](tasks.md)。
- 给项目配工作流：[workflow.md](workflow.md)。
- 接企业微信：[wecom.md](wecom.md)。
