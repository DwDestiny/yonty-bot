# 上手：从零到第一次派活

[中文](quickstart.md) | [English](en/quickstart.md)

> 6.6.0 · 2026-12-20 · 维护：Yonty Bot contributors

这篇走最短路径：跑命令行上手向导，接好智能体和 IM，生成实例，私聊机器人收到回复，再给新仓库指定主负责人并派一个后台任务。每一步都写“看到什么算成功”。文中的路径和名字是示例，换成你自己的。

- 飞书后台的点选清单见 [setup.md](setup.md) 第 3 节；企业微信见 [wecom.md](wecom.md)。
- 全部配置项见 [config.md](config.md)，排障见 [troubleshooting.md](troubleshooting.md)。
- 也可以让 Claude Code 照 [guide.md](guide.md) 帮你装；它负责同样的准备、生成和验收。

## 0. 先弄清三个角色

- **主人**是装机器人的你。服务只认你的 IM 发送人 ID，消息里自称“我是老板”不算数。
- **主控**只协调。它不直接替你派后台任务，而是把你的原话交给负责的成员。
- **项目主负责人**是每个项目里的一个成员。项目没有主负责人，`handoff` 和 `dispatch` 都不会开工。

机器人用这台机器上登录好的智能体账号和额度。能跑命令的会话和你用同一个系统用户，请把服务放在可信的机器上。

## 0.1 先试 30 秒，或选安装入口

不装依赖、不联网、不需要凭据，先在仓库根目录跑 `python3 scripts/demo.py`（交互式）或 `python3 scripts/demo.py --auto --fast`（非交互，四个场景完整跑完并清理临时实例），脚本见 [scripts/demo.py](../scripts/demo.py)。

正式安装按机器和场景选：

- 新 Linux 服务器一键安装：`curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash`（或在已克隆的仓库运行 `bash install.sh`，见 [install.sh](../install.sh)）。脚本校验 Python 3.9+ 和 git，克隆或更新源码后启动交互式 `scripts/setup.py` 向导（`--demo` 直接跑 30 秒本地演示，`--dry-run` 只检查不写盘）；向导生成实例并打印服务安装命令，不替你安装或启动服务。
- 已有检出跑上手向导：`python3 scripts/setup.py`（本页第 3 节）。
- 可编辑包与 `yonty-bot` CLI：`python3 -m pip install -e .`（见 [pyproject.toml](../pyproject.toml)），之后可用 `yonty-bot version`、`yonty-bot doctor [--lang en|zh]`、`yonty-bot demo`、`yonty-bot setup`；入口在 [scripts/cli.py](../scripts/cli.py)，检出里不装也能直接 `python3 scripts/cli.py <子命令>`。
- 容器部署：在仓库根运行 `docker compose -f docker/docker-compose.yml up`（见 [docker/docker-compose.yml](../docker/docker-compose.yml)）。镜像默认 `CMD` 跑安全的四场景演示（`scripts/cli.py demo --auto`）；生产自托管时按 compose 注释挂载仓库外实例目录（`python3 scripts/setup.py` 默认建在 `~/work/mybot`，设 `YONTY_INSTANCE_DIR=~/work/mybot`）并覆盖 `command` 启动 `python3 /data/instance/bridge.py`。

## 1. 准备机器

在要装机器人的机器上检查这些命令：

```bash
python3 --version         # 需要 3.9 以上
git --version
node --version            # 共享网关要 18 或更新，推荐 22；没有也能退回 lark-cli
npm --version
claude --version
lark-cli --version
systemctl --user is-system-running
bwrap --version
systemd-run --version
```

看到什么算成功：每条都打印版本号或状态；`systemctl` 打印 `running` 或 `degraded` 即可。`bwrap` 和 `systemd-run` 是 Linux 依赖，Mac 的差异见 [setup.md](setup.md) 第 1 节。

### Linux 支持矩阵

最低版本：Python **3.9**。Node.js **18** 只是飞书共享网关的前提（推荐直接装 Node.js 22 LTS）；Node.js 缺失或太旧不挡安装和升级，飞书会退回 lark-cli 传输。还要有 `git`、`bubblewrap`（命令名 `bwrap`）、`systemd-run`、系统时区数据 `tzdata` 和 CA 证书；真实服务器上用户级 systemd 要能用，并打开 linger。下面是容器和 freshly installed 系统里核过的组合：

| 系统 | 系统自带 Python | 系统自带 Node.js | 支持情况 |
| --- | --- | --- | --- |
| Debian 12 | 3.11 | 18 | 支持 |
| Debian 13 | 3.13 | 20 | 支持 |
| Ubuntu 22.04 | 3.10 | 12 | 支持；最小系统还要装 `tzdata`，自带 Node.js 12 时退回 lark-cli，想用共享网关先装 Node.js 22 LTS |
| Ubuntu 24.04 | 3.12 | 18 | 支持 |
| Rocky Linux 9 | 3.9 | 16 | 支持；自带 Node.js 16 时退回 lark-cli，想用共享网关先装 Node.js 22 LTS |
| Fedora 最新 | 3.13 或更新 | 20 或更新 | 支持 |

Windows 和 Alpine 不在支持矩阵里。macOS 的差异仍见 [setup.md](setup.md) 第 1 节。

Debian/Ubuntu 补系统包：

```bash
sudo apt update && sudo apt install git bubblewrap systemd tzdata ca-certificates curl xz-utils
```

Rocky/Fedora 补系统包（Rocky 镜像自带的 `curl-minimal` 已经提供 `curl` 命令，不要再点名安装 `curl` 包，否则会和它冲突）：

```bash
sudo dnf install git bubblewrap systemd tzdata ca-certificates xz
```

飞书共享网关要 Node.js 18 或更新，推荐直接装 Node.js 22 LTS；NodeSource 的 `nodejs` 包自带 `npm`。Debian/Ubuntu：

```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install nodejs
node --version && npm --version
```

Rocky/Fedora：

```bash
curl -fsSL https://rpm.nodesource.com/setup_22.x | sudo bash -
sudo dnf install nodejs
node --version && npm --version
```

`lark-cli` 也是要用 `npm` 装的命令行：Node.js 太旧只是不挡向导和升级流程，不等于这台机器可以不用 Node.js；走飞书时先装好 Node.js/npm，再装 `lark-cli`。Linux 上系统目录通常归 root，全局 npm 目录先放到用户目录，避免 `npm install -g` 因权限失败或要求 sudo：

```bash
npm config set prefix ~/.local
export PATH="$HOME/.local/bin:$PATH"   # 也写进 shell 的启动文件
npm install -g @anthropic-ai/claude-code
npm install -g @larksuite/cli
```

智能体登录由你自己做，向导只检测、不替你登录。Claude 用：

```bash
claude auth login
```

agy、Devin、Pi、ZCode 是可选的；要用哪家就照哪家的官方 CLI 当前说明安装并登录。没登录也不要紧，向导会列出每家不能用的原因和你该自己执行的命令。

卡住去哪看：[troubleshooting.md](troubleshooting.md) 第 1 节“命令找不到”。

## 2. 准备 IM 应用

飞书最短路径：没有应用时让 `lark-cli` 带你建一个：

```bash
lark-cli config init --new
```

然后在飞书开发者后台完成四件事：开机器人能力、加三项消息权限、订阅 `im.message.receive_v1`（长连接）、发布版本。逐项清单见 [setup.md](setup.md) 第 3 节。不要开“读取群内所有消息”。

已经有应用时，拿到它的 App ID 和 App Secret 即可；向导会把它们写进实例自己的 `lark-cli` 配置（用户级的 `~/.lark-cli` 不动）并先向飞书校验。

向导还会问主人的 `open_id`：按 `bash scripts/ids.sh` 或开发者后台的信息拿到，手工填。实例建完后，向导会打出一条 `lark-cli auth login` 命令（带着实例自己的配置目录），照抄执行一次，主人用户登录态才在实例里；这条登录命令同样由你自己跑。细节见 [setup.md](setup.md) 第 4 节。

企业微信改用 [wecom.md](wecom.md) 的智能机器人 Bot ID 和 Secret。向导写实例自己的 JSON 凭据文件，权限是 `0600`。

## 3. 克隆仓库，跑上手向导

```bash
git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
python3 scripts/setup.py
```

向导按固定顺序走七步：

1. 选语言（`zh`/`en`，缺省跟系统 locale），并做系统前提预检；Python 太旧、缺 `tzdata` 时，一开始就用一句话说清缺什么和怎么装；缺 `git`/`bwrap`/`systemd-run` 由第 6 步体检查出并带装法；Node.js 缺失或太旧只提示，不挡安装。
2. 检测本机智能体，列出每家能不能用和原因；它不会替你执行登录命令。
3. 选主控智能体，只能选可用的。
4. 选飞书或企业微信，填凭据并向 IM 校验。交互输入 secret 不回显。
5. 调 `scripts/scaffold.py` 生成实例。
6. 复用 `/status` 的依赖检查做体检。
7. 打印下一步：第一句发什么、三条常用命令。

中途某一步没过，它会写清为什么、怎么办。修好以后按回车只重试这一步。实例的文件先生成到实例旁的暂存目录，全部成功才逐个换进实例：生成失败、换到一半失败，或者 `Ctrl-C`、`Ctrl-D`、主动放弃，都不会留下半个实例，已有的实例一个字节不动，没跑完的退出码都是 1。重跑同一个实例目录时，现值会作为缺省，没改的凭据不重写。

看到什么算成功：最后打印 `上手向导完成`，并给出服务启动命令、第一句话和三条常用命令。实例目录里有 `config.json`、`bridge.py`、`tasks.py`、`rules.md`、`hooks/`、`workflows/` 和服务文件。

### 安装/升级被打断怎么办

向导把生成的文件换进实例的那一下被打断（断电、进程被杀、终端被关），不用手工修：**再跑一次同一条命令就会自动回滚**。向导和 `scripts/scaffold.py` 一开头先看实例目录里有没有换入日志 `.yb-setup-journal.json`，有就按它只用 rename 把实例还原到换入之前的样子，再接着往下做，回滚时打印「先按换入日志回滚」「实例已回滚到上次换入之前的样子」。`current` 留到最后才切，所以被打断那一刻它指着的仍是一个完整的版本。Linux 上服务每次启动前也会先做这一步（服务单元的 `ExecStartPre` 调 `scripts/recover_install.py`），原因那一行在系统日志里：`journalctl --user -u <服务名>`。没还原干净时服务照常启动（这一步不挡启动），bot 启动后发给主人的第一条消息和 `/status` 里会写清：上次安装/升级没收尾、哪些文件已经是新的、哪些还是旧的、怎么办——照提示修好原因后重跑同一条命令，或重启服务让它接着回滚。macOS 没有启动前回滚这一步，重跑一次向导或 `scaffold.py` 就行。

要看的文件就一个：实例目录里的 `.yb-setup-journal.json`。它旁边偶尔会多一个 `.yb-setup-journal.json.<一串字符>.tmp`：那是进度写了一半的旧文件，没有用处，下次运行开头自动清掉，不用管。

| 看到什么 | 意思 | 怎么办 |
| --- | --- | --- |
| 没有这个文件 | 没有被打断的换入，实例是完整的 | 不用管 |
| 有；重跑后打印「实例已回滚…」，文件没了 | 已经还原，实例和换入之前一样 | 不用管 |
| 有；重跑后说「有 N 条没能还原」 | 点名的那几条没写回（备份找不到了、磁盘满） | 按它上面的回滚提示处理：备份在实例旁边的 `.<实例名>.yb-setup-*/backup/`（实例是挂载点时在实例里面），照日志挪回原路径，或修好原因再跑一次 |
| 有；说「按换入日志回滚要经过软链接」 | 回滚要经过的某一级目录是软链接，照日志做会动到实例外，所以整份没动 | 照它点名的路径，把那一级换成普通文件或目录，再重跑一次；向导会拒哪些布局见 [setup.md](setup.md) 第 0 节 |
| 有；说「有 N 条不合格，按损坏处理」 | 日志的内容写坏了（哪一条、哪个字段不对会点名），实例里的文件一个没动 | 照暂存目录里的 `backup/` 手工核对还原，再删掉这个日志重跑 |
| 有；说「换入日志读不了」 | 日志文件本身坏了 | 照暂存目录里的 `backup/` 手工核对还原，再删掉这个日志重跑 |

同一个实例同一时间只跑一个安装/升级：看到「另一个安装/升级正在跑」，等它做完再来，不用重复启动。

### 非交互模式

测试和 CI 用 `--answers`。带 `app_secret`、`bot_secret` 这类 secret 的答案只收 JSON 文件或标准输入（`--answers -`），不收命令行里的行内 JSON，避免 secret 进进程参数和 shell 历史；不含 secret 的短小答案可以直接给 JSON 字符串。推荐写文件并把权限设为 `0600`：

```json
{
  "language": "zh",
  "agent": "claude",
  "im": "feishu",
  "app_id": "cli_xxx",
  "app_secret": "xxx",
  "instance_dir": "/home/you/work/mybot",
  "workdir": "/home/you/work",
  "name": "小助手",
  "owner_name": "你",
  "owner_open_id": "ou_xxx",
  "bot_open_id": "ou_yyy"
}
```

然后：

```bash
chmod 600 answers.json
python3 scripts/setup.py --answers answers.json
```

企业微信把 `im` 写成 `wecom`，凭据键用 `bot_id`、`bot_secret`，主人键用 `owner_userid`。要给机器人额外可读写的目录，答案里写 `add_dirs`；要配全库搜索目录，写 `search_roots`。这两个键按 `config.json` 的形状写列表：`add_dirs` 是字符串列表，`search_roots` 是对象列表（`{"root": "...", "exclude": [...]}`，`exclude` 可省）。也接受单个字符串；字符串里多个目录仍可用英文逗号分隔，这时 `search_roots` 的 `exclude` 为空。没写这两个答案时它们保持为空；重跑已有实例时没写就沿用现值。某一步要准备多组答案时，对应值可以写成列表；失败后向导取下一组，只重试这一步。`add_dirs`、`search_roots` 例外：它们的列表就是答案本身，不是重试候选。`im`、`instance` 和容器键 `steps`、`credentials` 也只收字符串或答案对象，给成别的形状（列表，或里面没有向导认得的键的字典）向导不往下跑，退出码 2 并点名那个键。答案键下面再套一层字典也算类型错，哪怕里面的键向导认得（比如 `instance` 里再写一层 `instance_dir` 对象）；`--answers -` 读到的不是 JSON 对象（`null`、数组、字符串）同样退出码 2。

## 4. 验证缓存，装服务并启动

向导的体检只查依赖，不花模型额度。正式装服务前再验证一次缓存：

```bash
cd ~/work/mybot
python3 bridge.py --cache-check 3
```

看到什么算成功：结论是“正常”。这条命令会调用真实的 Claude Code，花一点额度。报错时按它打印的原因处理，或读 [cache.md](cache.md)。

然后执行向导/scaffold 打印的安装命令。Linux 上展开后通常是：

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/work/mybot/fcb-mybot.service ~/.config/systemd/user/ \
  && systemctl --user daemon-reload && systemctl --user enable --now fcb-mybot
sudo loginctl enable-linger $USER
```

服务名默认是 `fcb-<实例目录名>`。Mac 生成的是 launchd 的 `.plist`，同样执行打印出来的安装命令。

看到什么算成功：

```bash
systemctl --user status fcb-mybot
tail -f ~/work/mybot/logs/bridge.log
```

`status` 显示 `active (running)`；日志能看到启动行，没有连续 Traceback。

## 5. 私聊第一句话

在飞书或企业微信里私聊机器人：

```text
在吗
```

看到什么算成功：几秒内机器人先回复一条固定欢迎：它是什么、现在能做的三件事、下一步怎么给一个仓库建负责人；这句“在吗”也照常交给主控回复。日志里有一行 `recv`。

卡住去哪看：没有反应，先看 `logs/bridge.log` 有没有 `recv`。没有就是没收到消息，回 [setup.md](setup.md) 第 4 节单独验证飞书通道；有 `recv` 没回复，看后面的报错。

## 6. 给新仓库指定主负责人

这一步不能省。5.0 起，新仓库第一次派活前必须先有主负责人。先准备一个小的 git 仓库做试验：

```bash
mkdir -p ~/work/demo-shop
cd ~/work/demo-shop
git init -q
printf 'def add(a, b):\n    return a + b\n' > calc.py
git add calc.py
git -c user.name=You -c user.email=you@example.com commit -qm init
```

在私聊里发：

```text
/projects init ~/work/demo-shop Max
```

看到什么算成功：机器人回复 `demo-shop 的主负责人 Max 建好了`，并给出下一句直接派活的例句。再发 `/projects`，列表里 `demo-shop` 一行有 `主负责人 Max`。

## 7. 派第一个后台任务

直接对 Max 说：

```text
Max：在 ~/work/demo-shop 里给 calc.py 的 add() 补一个 unittest 测试。
验证命令用 python3 -m unittest。派成后台任务，做完告诉我。
```

看到什么算成功：

1. 你的消息上出现 `DONE` 表情，或收到一条说明已送到 Max 的消息。
2. 随后看到一条说明任务已排上的消息，里面有任务编号（例如 `demo-shop#2`）。
3. 发 `/tasks` 能看到任务；发 `/task demo-shop#N`（换成消息里的编号）能看到进度。
4. 完成后收到回报。写了验证命令时，结论为 `PASS` 才表示服务自己复跑 `python3 -m unittest` 通过。
5. 任务分支叫 `bot/demo-shop-N-<月日>`。本地试验仓库没有远端，所以没有合并请求；仓库有 GitHub（`gh` 登录好）或 Codeup 远端时，才会建草稿合并请求。

没写验证命令的活，结论是“没定验证命令，服务没复核”。不要把它当成“已验证”。

## 下一步

- 换主控智能体或模型：私聊机器人 `/model 主控 <智能体> [模型]`；看各家状态用 `/agents`。
- 直接对成员说话、看成员和项目：[members.md](members.md)。
- 日常使用、补充、取消、定时和云端：[usage.md](usage.md)。
- 任务全流程和命令表：[tasks.md](tasks.md)。
- 给项目配工作流：[workflow.md](workflow.md)。
- 接企业微信：[wecom.md](wecom.md)。
